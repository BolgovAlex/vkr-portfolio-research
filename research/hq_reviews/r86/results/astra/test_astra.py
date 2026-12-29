"""Авторские проверки PEERS. Без извлечения источников и торговых расчетов."""

from fractions import Fraction as Q
import json
from pathlib import Path
from statistics import median as reference_median
from tempfile import TemporaryDirectory
import unittest

import panel
import peers
import run
import scores

ROOT = Path(__file__).resolve().parents[5]


class Blind(dict):
    def get(self, key, default=None):
        if key == "T":
            raise AssertionError("target read")
        return super().get(key, default)

    def __getitem__(self, key):
        if key == "T":
            raise AssertionError("target read")
        return super().__getitem__(key)


class PeerRule(unittest.TestCase):
    def setUp(self):
        self.codes = [str(i) for i in range(8)]
        self.previous = {c: 100 for c in self.codes} | {"T": 120, "outside": 11}
        self.current = {c: 100+i for i, c in enumerate(self.codes)} | {"T": 555, "outside": 270}

    def test_blind_target_and_order(self):
        original = peers.estimate("T", self.codes, self.previous, self.current)
        for pos in range(9):
            order = self.codes[:pos] + ["T"] + self.codes[pos:]
            self.assertEqual(peers.estimate("T", order, self.previous, Blind(self.current)), original)
        for hidden in (1, 200000, None):
            visible = self.current | {"T": hidden}
            self.assertEqual(peers.estimate("T", reversed(self.codes+["T"]), self.previous, visible), original)
        self.assertEqual(original.donors, tuple(self.codes))
        self.assertNotIn("outside", original.donors)

    def test_exactly_seven_or_eight(self):
        ok = peers.estimate("T", self.codes, self.previous, self.current)
        self.assertEqual((ok.reason, ok.middle, ok.cents), ("OK", Q(207,200), Q(621,5)))
        fail = peers.estimate("T", self.codes[:-1]+["T"], self.previous, self.current)
        self.assertEqual((len(fail.donors), fail.reason, fail.cents), (7, "FEWER_THAN_8", None))
        for side in ("previous", "current"):
            p: dict = self.previous.copy()
            c: dict = self.current.copy()
            (p if side == "previous" else c)["5"] = None
            self.assertIsNone(peers.estimate("T", self.codes, p, c).cents)

    def test_missing_anchor_keeps_donors(self):
        p = self.previous | {"T": None}
        r = peers.estimate("T", self.codes, p, self.current)
        self.assertEqual((r.reason, len(r.donors), r.cents), ("NO_PREV", 8, None))
        self.assertEqual(peers.estimate("T", [], p, self.current).reason, "NO_PREV+FEWER_THAN_8")

    def test_equal_ratios_odd_even_and_distinct_price_levels(self):
        for n in (8, 9):
            p = {str(i): 3*(i+1) for i in range(n)}
            c = {str(i): 2*(i+1) for i in range(n)}
            result = peers.estimate("T", list(p), dict(p, T=55), c)
            self.assertEqual(result.cents, Q(110,3))
        self.assertEqual(peers.median([Q(5), Q(2), Q(3)]), 3)
        self.assertEqual(peers.median([Q(5), Q(2), Q(3), Q(3)]), 3)

    def test_bad_values_and_duplicate_codes(self):
        with self.assertRaises(ValueError):
            peers.estimate("T", self.codes+["1"], self.previous, self.current)
        for bad in (False, 0, -1, 103.5):
            with self.assertRaises(ValueError):
                peers.estimate("T", self.codes, self.previous, self.current | {"3":bad})


class WindowRule(unittest.TestCase):
    def test_no_future_and_no_filled_anchor(self):
        def quotes(day, value):
            rows = {}
            for i in range(1, 17):
                price = value if i == 1 else 100
                rows[str(i)] = dict(year="Y", signal="S", date=day, security_id=str(i),
                    ordinal=str(i), rows="1", status="UNKNOWN" if price is None else "CONDITIONAL",
                    cents="" if price is None else str(price), reason="BASIS" if price is None else "OK")
            return rows

        marks = quotes("S", 80)
        closes = {("Y","S","T"):quotes("T", None), ("Y","S","U"):quotes("U", 23),
                  ("Y","S","V"):quotes("V", 372)}
        def stream(dates):
            return panel.sessions(("Y", "S"), dates, marks, closes)

        before = list(stream(["T"]))
        self.assertEqual(before[0][1]["1"].result.cents, 80)
        self.assertEqual(before[0][1]["1"].previous_date, "S")
        original = list(stream(["T","U","V"]))
        self.assertEqual(original[:1], before)
        self.assertEqual(original[1][1]["1"].result.reason, "NO_PREV")
        self.assertNotIn("1", original[1][1]["2"].result.donors)
        self.assertEqual(original[2][1]["1"].result.cents, 23)
        closes["Y","S","V"] = quotes("V", 11111)
        self.assertEqual(list(stream(["T","U","V"]))[:2], original[:2])
        del closes["Y","S","V"]
        self.assertEqual(next(stream(["T","U","V"])), before[0])

    def test_duplicate_and_absent_input_stop(self):
        with self.assertRaises(panel.Stop):
            panel.keyed([{"x":"1"}, {"x":"1"}], ("x",))
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "out"
            self.assertEqual(run.build(root, out), "STOP")
            info = json.loads((out / "summary.json").read_text())
            self.assertEqual(info["reason"], "INPUT_ABSENT")
            self.assertEqual(info["gap_fact"], "UNKNOWN")
            self.assertFalse((out / "estimates.csv").exists())


class MetricRule(unittest.TestCase):
    def test_exact_ranks_and_strict_threshold(self):
        values = [Q(n) for n in range(1, 19)] + [Q(-100), Q(100)+Q(1,10**10)]
        m = scores.metric(values, list(range(20)))
        self.assertEqual((m["p50_bp"], m["p95_bp"], m["above100"]), (10, 100, 1))
        self.assertEqual(m["date_p95_bp"], 100)
        self.assertEqual(m["mean_signed_bp"], sum(values)/20)
        self.assertEqual(run.fmt(m["max_bp"]), "100.000000")

    def test_equal_dates_and_empty_group(self):
        m = scores.metric([Q(10), Q(20), Q(-110)], ["a","a","b"])
        self.assertEqual(m["date_mae_bp"], Q(125,2))
        self.assertEqual(m["date_above100_share"], Q(1,2))
        self.assertEqual(m["date_p50_bp"], 20)
        self.assertEqual(m["date_signed_bp"], Q(-95,2))
        empty = scores.metric([], [])
        self.assertEqual((empty["status"],empty["mae_bp"]), ("UNKNOWN",None))
        self.assertIsNone(scores.comparison([])[0]["win_share"])

    def test_top_ten_uses_absolute_changes_not_winners(self):
        m = panel.Mask
        rows = [m(("Y","S","a","A"),False,{"PEERS": Q(77), "PREV":Q(1)}),
                m(("Y","S","a","B"),False,{"PEERS": Q(1), "PREV":Q(77)}),
                m(("Y","S","b","A"),False,{"PEERS": Q(100), "PREV":Q(0)})]
        rows.extend(m(("Y","S",str(i),"A"),False,{"PEERS":Q(0),"PREV":Q(i)}) for i in range(9))
        stat, ranked = scores.comparison(scores.day_scores(rows, "PREV"))
        self.assertEqual((ranked[0].mass, ranked[0].gain, ranked[1].gain), (152, 0, -100))
        self.assertEqual((stat["wins"],stat["losses"],stat["ties"]), (9,2,1))
        self.assertEqual(stat["top_gain_bp"]+stat["rest_gain_bp"], stat["gain_bp"])
        self.assertEqual(stat["top_gain_bp"], Q(-64,12))
        self.assertEqual(stat["without_top_gain_bp"], 0)

    def test_median_ties_and_insertion_outside_the_two_center_values(self):
        for initial in ([1,2,2,3,3,4,4,6], [1,1,1,3,3,4,5,6,7], [5]*8, [5]*9):
            x = list(map(Q, initial))
            n = len(x)
            h = n // 2
            for r in map(Q, range(9)):
                clipped = max(x[h-1], min(x[h + n%2], r))
                predicted = (clipped+x[h])/2 if n%2 else clipped
                self.assertEqual(reference_median(x+[r]), predicted)
                self.assertLessEqual(abs(predicted-r), abs(reference_median(x)-r))

    def test_one_date_one_vote_and_signs(self):
        m = panel.Mask
        rows = [m(("Y","S","a",str(i)),False,{"PEERS": Q(-1), "PREV":Q(4)}) for i in range(3)]
        rows.append(m(("Y","S","b","B"),False,{"PEERS":Q(7),"PREV":Q(0)}))
        stat, _ = scores.comparison(scores.day_scores(rows, "PREV"))
        self.assertEqual((stat["gain_bp"],stat["date_gain_bp"]), (Q(1,2),-2))
        self.assertEqual(stat["date_win_share"], Q(1,2))
        self.assertIsNone(stat["without_top_gain_bp"])


class USProjection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        panel.verify(ROOT)
        base = ROOT / panel.REVIEWS
        cls.pred, cls.truth = panel.forecasts(base)
        cls.masks, cls.gaps = panel.labels(base, cls.pred, cls.truth)
        cls.reference = panel.keyed(panel.read(base / "r86/baseline/masked.csv"))

    def test_all_donors_from_independent_masked_projection(self):
        # Иная реализация через разность множеств, опоры штаба и statistics.median
        daily = {}
        for k,r in self.reference.items():
            peers_here = daily.setdefault(k[:3], {})
            if self.truth[k]["ordinal"] and r["close_cents"] and r["prev_cents"]:
                peers_here[k[3]] = Q(int(r["close_cents"]), int(r["prev_cents"]))
        for key, forecast in self.pred.items():
            ratios = daily[key[:3]]
            codes = sorted(set(ratios)-{key[3]})
            self.assertEqual(forecast.result.donors, tuple(codes))
            ordinals = sorted(int(self.truth[key[:3]+(c,)]["ordinal"]) for c in codes)
            self.assertEqual(forecast.donor_ordinals, " ".join(map(str, ordinals)))
            prev = self.reference[key]["prev_cents"]
            middle = reference_median([ratios[c] for c in codes]) if len(codes) >= 8 else None
            self.assertEqual(forecast.result.middle, middle)
            expected = int(prev)*middle if prev and middle else None
            self.assertEqual(forecast.result.cents, expected)

    def test_known_gaps_focus_and_no_recovery_as_truth(self):
        self.assertEqual((len(self.pred),len(self.masks),len(self.gaps)), (18085,17677,408))
        self.assertFalse(set(self.gaps) & {r.key for r in self.masks})
        focus = [k for k,g in self.gaps.items() if g["focus"]=="1"]
        self.assertEqual(len(focus), 20)
        self.assertTrue(all(self.pred[k].result.cents is not None for k in focus))
        self.assertEqual(sum(self.pred[k].result.cents is not None for k in self.gaps), 38)
        self.assertEqual(sum(g["recovery"]=="CASH_ONLY" for g in self.gaps.values()), 10)
        self.assertEqual(sum(r.event for r in self.masks), 246)
        self.assertEqual(sum("MEAN5" in r.errors for r in self.masks), 14214)
        k = ("2019","2019-01-31","2019-02-13","CUSIP.29364G103")
        self.assertEqual(self.pred[k].result.cents, 9086*Q(1705,1707))
        self.assertEqual(self.gaps[k]["fact"], "UNKNOWN")

    def test_all_estimated_gaps_are_event_rows(self):
        rows = run.overview(self.pred, self.masks, self.gaps)
        by_group = {r["sample"]:r for r in rows if r["year"] == "BOTH"}
        with_event, others = by_group["GAP_EVENT"], by_group["GAP_NO_EVENT"]
        self.assertEqual((with_event["available"], with_event["keys"]), (38, 40))
        self.assertEqual((others["available"], others["keys"]), (0, 368))
        for k, g in self.gaps.items():
            self.assertEqual(g["event"], int(self.truth[k]["event_rows"]) > 0)

    def test_same_day_is_old_window_and_next_session_resets(self):
        old = [p for k,p in self.pred.items() if k[2]=="2021-11-30"]
        self.assertTrue(old and all(p.previous_date=="2021-11-29" for p in old))
        self.assertEqual({k[1] for k in self.pred if k[2]=="2021-11-30"}, {"2021-10-29"})
        new = [p for k,p in self.pred.items() if k[1]=="2021-11-30" and k[2]=="2021-12-01"]
        self.assertTrue(new and all(p.previous_date=="2021-11-30" for p in new))

    def test_both_parities_and_eligibility(self):
        counts, examples = run.exclusion(self.masks, self.pred, self.truth)
        self.assertEqual((counts["ODD"],counts["EVEN"]), (7628,405))
        self.assertEqual(len(examples), 2)
        for row in examples:
            self.assertNotEqual(row["with_target_ratio"],row["without_target_ratio"])

    def test_each_baseline_and_signed_error(self):
        for m in self.masks:
            r = self.reference[m.key]
            actual = int(r["close_cents"])
            for name, field, d in (("PREV","prev_cents",1),("MEAN5","sum5_cents",5)):
                if r[field]:
                    self.assertEqual(m.errors[name], Q(10000*(int(r[field])-actual*d),actual*d))
                else:
                    self.assertNotIn(name,m.errors)

    def test_counts_and_annual_event_reversal(self):
        for method, expected in (("PREV",(10554,24,7072)), ("MEAN5",(10004,0,4210))):
            joint = [r for r in self.masks if method in r.errors and "PEERS" in r.errors]
            summary, _ = scores.comparison(scores.day_scores(joint, method))
            self.assertEqual(tuple(summary[k] for k in ("wins","ties","losses")), expected)
            self.assertGreater(summary["without_top_gain_bp"], 0)
        for year in panel.YEARS:
            joint = [m for m in self.masks if m.key[0]==year and m.event]
            gain = sum(abs(m.errors["PREV"])-abs(m.errors["PEERS"]) for m in joint)
            self.assertEqual(gain<0, year=="2019")
