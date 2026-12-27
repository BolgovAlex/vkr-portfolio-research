"""Авторские проверки на синтетике и разрешенной парной сетке"""
import hashlib
import itertools
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from collections import Counter
from fractions import Fraction as Q
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import panel
import run
import scores as s


def independent(y, qs):
    # Равносильная запись через максимум двух прямых
    return sum(max(t * (y - q), (t - 100) * (y - q)) for t, q in zip((5, 50, 95), qs)) / 300


class Synthetic(unittest.TestCase):
    def test_loss_sign_and_ties(self):
        self.assertEqual(s.loss(Q(1), Q(2), Q(1, 20)), Q(19, 20))
        self.assertEqual(s.loss(Q(2), Q(1), Q(1, 20)), Q(1, 20))
        tied = dict(signal="s", month="m", security_id="i", status="OK", y=Q(0), exit="d")
        tied.update({m + "_q" + k: "0" for m in panel.MODELS for k in panel.LEVELS})
        scores, levels, _ = s.evaluate([tied])
        self.assertEqual(scores[0]["delta"], 0)
        self.assertTrue(all(r["below_history"] == r["below_boosted"] == 0 for r in levels))

    def test_extrema_with_coincidences_and_domain_clipping(self):
        for h, b in [((-6, -5, -4), (-3, 0, 1)), ((0, 0, 0), (0, 0, 0)),
                     ((-2, 0, 1), (-1, 1, 2)), ((-2, 0, 4), (-6, -5, -3))]:
            h, b = [tuple(Q(v, 4) for v in group) for group in (h, b)]
            lo, hi, nodes = s.envelope(h, b)
            ys = [Q(i, 40) for i in range(-40, 81)] + [Q(10**7)]
            checks = [independent(y, b) - independent(y, h) for y in ys]
            self.assertEqual((lo, hi), (min(checks), max(checks)))
            self.assertEqual(len(nodes), 8)
            self.assertTrue(all(n["feasible"] == (n["y_test"] >= -1) for n in nodes))
            self.assertEqual(s.envelope(b, h)[:2], (-hi, -lo))

    def test_rights_boundary_and_zero(self):
        grid = {"one": (["a", "b"], []), "two": (["c", "d"], [])}
        days = panel.interval(grid, "one", "two")
        self.assertEqual(days, [("one", "b"), ("two", "c")])
        self.assertEqual(panel.interval(grid, "one", None), [("one", "b")])
        event = dict(event_type="dividends", cash_per_share_usd="0", source_cash_usd="0",
                     source_status="cash_amount_and_payable_supported", basis_failure="False",
                     cash_failure="False", usability="CONDITIONAL")
        self.assertEqual(panel.amount(event), 0)
        for changes in (dict(event_type="splits"), dict(basis_failure="True"),
                        dict(cash_failure="True"), dict(cash_per_share_usd=""), dict(usability="STOP")):
            self.assertIsNone(panel.amount(event | changes))
        entry, exit_key = ("one", "a", "id"), ("two", "c", "id")
        events = {entry: [event | dict(cash_failure="True")],
                  exit_key: [event | dict(cash_per_share_usd="1.25", source_cash_usd="1.25")]}
        covered = {("one", "b", "id"): dict(event_rows="0", source_observation="NO_SOURCE_ROW"),
                   exit_key: dict(event_rows="1", source_observation="REPORTED")}
        audit, gaps, details = panel.rights(days, "id", covered, events)
        self.assertEqual((audit["rights_checked_usd"], gaps, len(details)), (Q(5, 4), [], 1))
        missing, gaps, _ = panel.rights(days, "id", {}, events)
        self.assertIsNone(missing["rights_checked_usd"])
        self.assertEqual(len(gaps), 2)
        events[exit_key] *= 2
        conflict, gaps, _ = panel.rights(days, "id", covered, events)
        self.assertIsNone(conflict["rights_checked_usd"])
        self.assertEqual(gaps, [("c", "COVERAGE_MISMATCH"), ("c", "DUPLICATE_dividends")])

    def test_price(self):
        row = dict(admissible="OK", reason="", source_rows="1", unit="USD", basis_failure="false",
                   cash_failure="false", source_status="conditional_nominal_vendor_close",
                   share_factor_from_anchor="1", admissible_close_usd="10", source_close_usd="10")
        self.assertEqual(panel.price(row), (10, ""))
        for changes in (dict(share_factor_from_anchor="2"), dict(basis_failure="true"),
                        dict(admissible_close_usd=""), dict(source_rows="2"),
                        dict(source_close_usd="0", admissible_close_usd="0")):
            self.assertIsNone(panel.price(row | changes)[0])
        self.assertEqual(panel.price(row | dict(admissible="UNKNOWN", reason="NO")), (None, "NO"))
        self.assertIsNone(panel.price(None)[0])

    def test_duplicates_and_hash_stop(self):
        with self.assertRaisesRegex(ValueError, "DUPLICATE"):
            panel.index([{"key": "x"}] * 2, "key")
        with self.assertRaisesRegex(ValueError, "KEYS"):
            panel.predictions({("s", "id"): 1}, [])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / (panel.HERE / "inputs.sha256").read_text().split()[1]
            path.parent.mkdir(parents=True)
            path.write_text("changed")
            with self.assertRaisesRegex(ValueError, "SHA256"):
                run.run(Path(temp), Path(temp) / "no_result")
            self.assertFalse((Path(temp) / "no_result").exists())


class Development(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.issues, cls.events = panel.load(ROOT)
        cls.keys, cls.levels, cls.nodes = s.evaluate(cls.rows)
        cls.comparison, cls.removed, cls.quantiles = s.aggregate(cls.keys, cls.levels)

    def test_full_frame(self):
        self.assertEqual((len(self.rows), len(self.levels)), (192, 576))
        self.assertEqual(len({(r["signal"], r["security_id"]) for r in self.rows}), 192)
        self.assertEqual(Counter(r["month"] for r in self.rows),
                         {f"2020-{i:02}": 16 for i in range(1, 13)})
        self.assertEqual(Counter(r["active_at_exit"] for r in self.rows), {1: 124, 0: 52, None: 16})
        self.assertTrue(all(r["checked_days"] == r["required_days"] for r in self.rows))
        self.assertEqual(sum(r["checked_days"] for r in self.rows if r["exit"]), 3696)
        self.assertEqual({r["date"] for r in self.issues if r["date"]},
                         {"2020-06-12", "2020-10-08", "2020-12-14"})
        self.assertEqual(len(self.issues), 19)
        self.assertEqual(sum(r["source_signal"] != r["signal"] for r in self.events), 2)

    def test_labels_by_direct_date_filter(self):
        records = ROOT / panel.SOURCE / "results"
        prices = {(r["date"], r["security_id"]): Q(r["admissible_close_usd"])
                  for r in panel.table(records / "terra_a/execution.csv") if r["admissible"] == "OK"}
        events = panel.table(records / "terra_b/final/events.csv")
        dates = [r["execution"] for r in panel.table(ROOT / panel.SOURCE / "inputs/windows.csv")]
        for row, key in zip(self.rows, self.keys, strict=True):
            i = dates.index(row["entry"])
            if i == 11:
                self.assertEqual((row["exit"], row["y"], key["lower"], key["upper"]), (None,) * 4)
                continue
            sid = row["security_id"]
            start, end = dates[i:i + 2]
            self.assertEqual(row["exit"], end)
            actions = [e for e in events if e["security_id"] == sid and start < e["date"] <= end]
            self.assertEqual(len(actions), row["event_rows"])
            if any(e["usability"] == "STOP" for e in actions):
                self.assertEqual((row["y"], row["dividends_usd"], key["delta"]), (None,) * 3)
                continue
            cash = sum(Q(e["cash_per_share_usd"]) for e in actions)
            y = (prices[end, sid] + cash) / prices[start, sid] - 1
            self.assertEqual(y, row["y"])
            for m, k in zip(panel.MODELS, ("history", "boosted")):
                direct = independent(y, [Q(row[m + "_q" + t]) for t in panel.LEVELS])
                self.assertEqual(key[k], direct)
            self.assertEqual(key["boosted"] - key["history"], key["delta"])

    def test_joint_sharp_bounds(self):
        # Декартово произведение узлов двух неизвестных, одно y на тройку и на обе модели
        vectors = []
        for row in self.rows:
            if row["exit"] is None or row["y"] is not None:
                continue
            h, b = [[Q(row[m + "_q" + t]) for t in panel.LEVELS] for m in panel.MODELS]
            nodes = [n for n in self.nodes if n["signal"] == row["signal"]
                     and n["security_id"] == row["security_id"]]
            self.assertEqual(len(nodes), 8)
            self.assertEqual(Counter(n["y_test"] for n in nodes), Counter(h + b + [Q(-1), max(h + b) + 1]))
            self.assertTrue(nodes[0]["left_tail"] and nodes[-1]["right_tail"])
            for node in nodes:
                y = node["y_test"]
                self.assertEqual(independent(y, b) - independent(y, h), node["delta"])
            vectors.append([n["delta"] for n in nodes])
        self.assertEqual(len(vectors), 2)
        known = sum(k["delta"] for k in self.keys if k["delta"] is not None)
        bounds = [10000 * (known + sum(v)) / 176 for v in itertools.product(*vectors)]
        result = self.comparison[0]
        self.assertEqual((min(bounds), max(bounds)), (result["lower_bp"], result["upper_bp"]))
        self.assertLess(max(bounds), 0)

    def test_contributions_and_quantile_counts(self):
        overall = self.comparison[0]
        self.assertEqual((overall["paired"], overall["calendar"], overall["unknown"]), (174, 176, 2))
        self.assertEqual(overall["delta_bp"], overall["boosted_bp"] - overall["history_bp"])
        for field in ("month", "security_id"):
            self.assertEqual(sum(r["contribution_bp"] for r in self.comparison
                                 if r["group"] == field and r["paired"]), overall["delta_bp"])
        all_q = [r for r in self.quantiles if r["group"] == "all"]
        self.assertEqual([(r["below_history"], r["below_boosted"]) for r in all_q],
                         [(13, 18), (83, 85), (161, 166)])
        self.assertEqual(sum(r["delta_bp"] for r in all_q) / 3, overall["delta_bp"])
        self.assertEqual(len(self.quantiles), 3 * len(self.comparison))

    def test_exclusion_by_subtraction(self):
        overall = self.comparison[0]
        self.assertEqual(Counter(r["group"] for r in self.removed), {"month": 11, "security_id": 54})
        groups = {(r["group"], r["name"]): r for r in self.comparison}
        for after in self.removed:
            drop = groups[after["group"], after["removed"]]
            for field, den in [("lower_bp", "calendar"), ("upper_bp", "calendar"), ("delta_bp", "paired")]:
                self.assertEqual(after[den] + drop[den], overall[den])
                self.assertEqual(after[field] * after[den] + drop[field] * drop[den],
                                 overall[field] * overall[den])
                self.assertEqual(after[field] - overall[field], after["change_" + field])
            if after["removed"] == "2020-04":
                self.assertGreater(after["lower_bp"], 0)
            else:
                self.assertLess(after["upper_bp"], 0)

    def test_written_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "report"
            run.run(ROOT, out)
            doc = json.loads((out / "summary.json").read_text())
            self.assertEqual(doc["limits"]["used"], 0)
            self.assertEqual(doc["limits"]["strict"]["status"], "STOP")
            self.assertEqual(doc["unresolved"]["status"], "UNKNOWN")
            self.assertEqual(doc["deletions"]["different_sign"], ["2020-04"])
            self.assertEqual(Q(doc["exact"]["upper"]), self.comparison[0]["upper_bp"] / 10000)
            self.assertEqual(ET.parse(out / "figure.svg").getroot().get("viewBox"), "0 0 1180 752")
            self.assertIn("(figure.svg)", (out / "section.md").read_text())
            hashes = (out / "sha256.txt").read_text().splitlines()
            self.assertEqual(len(hashes), len(list(out.iterdir())) - 1)
            for pair in hashes:
                sha, filename = pair.split()
                self.assertEqual(sha, hashlib.sha256((out / filename).read_bytes()).hexdigest())
            with self.assertRaises(FileExistsError):
                run.run(ROOT, out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
