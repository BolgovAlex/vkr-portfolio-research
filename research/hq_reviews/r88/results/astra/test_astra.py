"""Авторские проверки R88 на точных дробях и утвержденных проекциях"""

import csv
import json
import sys
import tempfile
import unittest
from collections import Counter
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

from metrics import analyze, cta_statistics, day, p95, statistics, weights
from panel import KEY, adjust, errors, indexed, key, known_panel, transfer_panel, transfer_row
from run import run


class Formula(unittest.TestCase):
    def test_strict_bound_and_ties(self):
        b, x = Q(1050), Q(1000)
        for rate, expected in ((Q(0), "TIE"), (Q("0.5"), "WIN"),
                               (Q("0.9999999999999"), "WIN"), (Q(1), "TIE"),
                               (Q("1.0000000000001"), "LOSS")):
            with self.subTest(rate=rate):
                value, status, _ = adjust(b, rate)
                self.assertEqual(status, "OK")
                self.assertEqual(errors(b, value, x)[3:], (Q(1), expected))
        self.assertEqual(errors(b, Q(950), x)[:3], (500, 500, 0))

    def test_low_or_exact_start(self):
        for b in (Q(95), Q(100)):
            self.assertEqual(errors(b, adjust(b, Q("0.01"))[0], Q(100))[-1], "LOSS")

    def test_inadmissible_estimates(self):
        self.assertEqual(adjust(None, Q(1)), (None, "UNKNOWN", "NO_ESTIMATE"))
        self.assertEqual(adjust(Q(5), None), (None, "UNKNOWN", "NO_RATE"))
        self.assertEqual(adjust(Q(5), Q(0)), (Q(5), "OK", ""))
        for b, r in ((100, 1), (99, 1), (0, 0), (101, -1)):
            self.assertEqual(adjust(Q(b), Q(r))[1], "STOP")
        with self.assertRaises(ValueError):
            errors(Q(5), Q(4), Q(0))

    def test_no_target_feedback(self):
        k = ("2019", "2018-12-31", "2019-01-02", "X")
        ref = dict(symbol="X", basis="TEST", identity="UNKNOWN", price_status_r86="UNKNOWN")
        pair = [transfer_row(k, "PREV", Q(130), ref | dict(cta_cents=str(x)), Q("0.25"), Q(x), "STOP")
                for x in (100, 150)]
        self.assertEqual([x["adjusted_cents"] for x in pair], [105, 105])
        self.assertEqual([x["cta_result"] for x in pair], ["WIN", "LOSS"])

    def test_quantile_boundary(self):
        self.assertEqual(p95([Q(9), Q(1)], [Q(1, 20), Q(19, 20)]), 1)
        self.assertEqual(p95(range(1, 22), [Q(1, 21)] * 21), 20)

    def test_equal_dates(self):
        data = [dict(year="2019", signal="2018-12-31", date=d, security_id=str(i))
                for i, d in enumerate(("2019-01-02", "2019-01-02", "2019-01-03"))]
        self.assertEqual(weights(data, "DATE"), [Q(1, 4), Q(1, 4), Q(1, 2)])
        self.assertEqual(weights(data, "KEY"), [Q(1, 3)] * 3)


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        hq = ROOT / "research/hq_reviews"
        cls.events = indexed(hq / "r82/shared/events.csv")
        cls.known = known_panel(hq, cls.events)
        cls.keys = set(map(key, cls.known))
        cls.scores, cls.ranges, cls.trials = analyze(cls.known)
        cls.priority, cls.nee = transfer_panel(hq, cls.events, cls.keys)
        cls.cta = list(cta_statistics(cls.priority))

    def test_all_events_no_selection(self):
        self.assertEqual(len(self.known), 984)
        self.assertEqual(self.keys, {k for k, e in self.events.items() if e["status"] == "CONDITIONAL"})
        self.assertEqual(Counter(k[0] for k in self.keys), {"2019": 125, "2021": 121})
        self.assertEqual(len({(*key(r), r["method"]) for r in self.known}), 984)
        self.assertEqual(len(set(map(day, self.known))), 171)
        self.assertTrue(self.keys.isdisjoint(map(key, self.priority)))

    def test_direct_identity_and_inputs(self):
        base = indexed(ROOT / "research/hq_reviews/r86/baseline/masked.csv", self.keys)
        for row in self.known:
            source = base[key(row)]
            b, x, r = row["estimate_cents"], row["truth_cents"], row["rate_usd"]
            self.assertEqual(x, Q(source["close_cents"]))
            self.assertEqual(r, Q(self.events[key(row)]["cash_usd"]))
            if row["status"] != "OK":
                self.assertEqual(row["status"], "UNKNOWN")
                self.assertIsNone(row["adjusted_absolute_bp"])
                self.assertTrue(row["reason"])
                self.assertFalse(source["sum5_cents"])
                continue
            if row["method"] == "PREV":
                self.assertEqual(b, Q(source["prev_cents"]))
            if row["method"] == "MEAN5":
                self.assertEqual(b * 5, Q(source["sum5_cents"]))
            self.assertEqual(row["adjusted_cents"], b - 100*r)
            self.assertEqual(row["adjusted_absolute_bp"], 10000 * abs((b - 100*r) / x - 1))
            self.assertEqual(row["boundary_usd"], (b-x)/50)
            self.assertEqual(row["result"] == "WIN", 0 < 50*r < b-x)
            self.assertEqual(row["result"] == "TIE", r == 0 or 50*r == b-x)

    def test_on_published_digits(self):
        row = next(r for r in self.known if r["method"] == "PEERS")
        self.assertEqual((row["estimate_cents"], row["adjusted_cents"]),
                         (Q("4325.207469"), Q("4289.707469")))
        ref = indexed(ROOT / "research/hq_reviews/r88/shared/reference.csv")
        source = indexed(ROOT / "research/hq_reviews/r86/acceptance/output/priority.csv")
        for r in self.priority:
            raw = source[key(r)][r["method"].lower() + "_cents"]
            nominal = ref[key(r)]["model_rate_usd"]
            self.assertEqual(r["estimate_cents"], Q(raw) if raw else None)
            self.assertEqual(r["model_rate_usd"], Q(nominal) if nominal else None)
            self.assertEqual(r["adjusted_cents"], Q(raw) - 100*Q(nominal) if raw and nominal else None)

    def test_coverage_and_wins(self):
        self.assertEqual(len(self.scores), 48)
        expected = {"PREV": (246, 144), "PEERS": (246, 173), "MEAN5": (187, 97), "MED5": (187, 98)}
        for r in self.scores:
            if r["sample"] == "COMMON":
                self.assertEqual(r["n"], {"2019": 98, "2021": 89, "ALL": 187}[r["year"]])
            if r["year"] == "ALL" and r["sample"] == "PAIR":
                self.assertEqual((r["n"], r["wins"]), expected[r["method"]])
            self.assertEqual(r["wins"]+r["losses"]+r["ties"], r["n"])
            self.assertEqual(r["mean_gain_bp"], r["mean_bp"]-r["adjusted_mean_bp"])

    def test_equivalent_replicated_dates(self):
        rows = [r for r in self.known if r["method"] == "PEERS"]
        counts = Counter(map(day, rows))
        expanded = [r for r in rows for _ in range(60 // counts[day(r)])]
        result = statistics(rows, "DATE")
        self.assertEqual(len(expanded), 60 * 171)
        for name in ("absolute_bp", "adjusted_absolute_bp"):
            values = sorted(x[name] for x in expanded)
            stem = "adjusted_" if name.startswith("adjusted_") else ""
            self.assertEqual(result[stem+"mean_bp"], sum(values)/len(values))
            self.assertEqual(result[stem+"p95_bp"], values[(19*len(values)+19)//20-1])

    def test_cluster_deletions_direct(self):
        self.assertEqual(len(self.ranges), 96)
        self.assertEqual(len(self.trials), 6936)
        for r in self.trials:
            if r["year"] != "ALL" or r["method"] != "PEERS" or r["sample"] != "PAIR":
                continue
            field = "date" if r["omit"] == "DATE" else "security_id"
            if r["omitted"] not in ("2019-01-30", "2021-12-02", "CUSIP.92343V104", "CUSIP.025537101"):
                continue
            kept = [x for x in self.known if x["method"] == "PEERS" and x[field] != r["omitted"]]
            exact = statistics(kept, r["weighting"])
            for name in ("n", "dates", "mean_gain_bp"):
                self.assertEqual(r[name], exact[name])
        flips = {(x["year"], x["method"], x["weighting"], x["omit"], x["changes"])
                 for x in self.ranges if x["changes"]}
        self.assertEqual(flips, {("2019", "MEAN5", "KEY", "SECURITY", 5),
                                 ("2019", "MEAN5", "KEY", "DATE", 3)})

    def test_transfer_coverage_and_unknown(self):
        self.assertEqual(len(self.priority), 80)
        self.assertEqual(Counter(x["reason"] for x in self.priority),
                         {"": 64, "NO_RATE": 12, "NO_ESTIMATE": 4})
        self.assertEqual(len(set(map(day, self.priority))), 19)
        self.assertTrue(all(x["r82_status"] == "STOP" for x in self.priority))
        self.assertEqual(sum(r["cta_gain_bp"] is not None for r in self.priority), 26)
        for r in self.priority:
            if r["cta_cents"] is None:
                self.assertEqual(r["cta_reason"], "NO_CTA_PAIR")
                self.assertIsNone(r["cta_absolute_bp"])
                self.assertIsNone(r["cta_adjusted_absolute_bp"])
            if r["model_rate_usd"] is None:
                self.assertEqual(r["status"], "UNKNOWN")
                self.assertIsNone(r["adjusted_cents"])
        self.assertTrue(all(r["status"] == "UNKNOWN" for r in self.cta if r["year"] == "2021"))

    def test_nee_not_a_rate_selection(self):
        self.assertEqual(len(self.nee), 16)
        m = next(r for r in self.nee if r["date"] == "2019-05-31" and r["method"] == "PREV")
        self.assertEqual((m["candidate_cents"], m["cta_cents"], m["adjusted_cents"]), (19821, 19821, 19769))
        self.assertEqual(m["candidate_cents"] - m["secondary_estimate_cents"], Q("-41.75"))
        self.assertGreater(m["gain_vs_original_bp"], 0)
        self.assertLess(m["gain_vs_secondary_bp"], 0)
        for row in self.nee:
            e = row["estimate_cents"] - row["candidate_cents"]
            self.assertEqual(row["gain_vs_secondary_bp"] < 0,
                             e < 50 * (row["model_rate_usd"] + row["secondary_usd"]))
        feb = next(r for r in self.nee if r["date"] == "2019-02-27" and r["method"] == "MEAN5")
        self.assertIsNone(feb["cta_cents"])
        self.assertEqual(feb["candidate_result"], "LOSS")

    def test_output_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            run(ROOT, out)
            self.assertEqual(len(list(out.iterdir())), 10)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["limits"]["portfolio_use"], "STOP")
            self.assertIn("173/246", (out / "section.md").read_text(encoding="utf-8"))
            for name in ("masked", "priority", "exceptions", "nee"):
                data = (out / (name+".csv")).read_bytes()
                self.assertNotIn(b"\r", data)
                records = list(csv.DictReader(data.decode("utf-8").splitlines()))
                self.assertEqual(tuple(records[0])[:4], KEY)
                keys = [(*key(x), x["method"], x.get("scope", "")) for x in records]
                self.assertEqual(keys, sorted(set(keys)))
            with self.assertRaises(FileExistsError):
                run(ROOT, out)
