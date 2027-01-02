import unittest

from api import concordance, feed


LABELS = feed.LABELS


def _case(cells, period="STRICT"):
    counts = {
        name: {left: dict.fromkeys(LABELS, 0) for left in LABELS}
        for name in ("LOSS_RANK", "LOSS_GROWTH", "RANK_GROWTH")
    }
    active = unknown = 0
    for loss, rank, growth, count in cells:
        active += count
        counts["LOSS_GROWTH"][loss][growth] += count
        if rank == "UNKNOWN":
            unknown += count
        else:
            counts["LOSS_RANK"][loss][rank] += count
            counts["RANK_GROWTH"][rank][growth] += count
    return {
        "period": period,
        "weight": "EQUAL",
        "active": active,
        "rank_unknown": unknown,
        "counts": counts,
    }


PARITY = [
    ("B", "B", "B", 1), ("B", "H", "H", 1),
    ("H", "B", "H", 1), ("H", "H", "B", 1),
]


def _ends(result, objective):
    return result["bounds"][objective]["low"], result["bounds"][objective]["high"]


class ConcordanceTest(unittest.TestCase):
    def test_strict_equal_exact_number(self):
        c = next(c for c in feed.cases() if c["id"] == "STRICT/EQUAL")
        result = concordance(c)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(_ends(result, "B"), (40, 56))
        self.assertEqual(_ends(result, "H"), (55, 71))
        self.assertEqual(_ends(result, "total"), (111, 111))
        self.assertEqual(_ends(result, "opposite"), (18, 18))
        self.assertEqual(result["shares"]["LOSS_GROWTH"]["numerator"], 133)
        self.assertEqual(result["shares"]["LOSS_GROWTH"]["denominator"], 204)
        self.assertEqual(result["shares"]["RANK_GROWTH"]["numerator"], 163)
        self.assertEqual(result["shares"]["RANK_GROWTH"]["denominator"], 203)

    def test_total_is_a_joint_objective_and_edges_have_witnesses(self):
        c = _case(PARITY)
        result = concordance(c)
        self.assertEqual(_ends(result, "B"), (0, 1))
        self.assertEqual(_ends(result, "H"), (0, 1))
        self.assertEqual(_ends(result, "total"), (1, 1))
        self.assertEqual(_ends(result, "opposite"), (1, 1))
        for name, bounds in result["bounds"].items():
            for edge in ("low", "high"):
                with self.subTest(objective=name, edge=edge):
                    cells = bounds["witnesses"][edge]["STRICT"]
                    self.assertEqual(_case(cells), c)
                    scores = {tuple(cell[:3]): cell[3] for cell in cells}
                    b = scores.get(("B", "B", "B"), 0)
                    h = scores.get(("H", "H", "H"), 0)
                    other = scores.get(("B", "B", "H"), 0) + scores.get(("H", "H", "B"), 0)
                    self.assertEqual({"B": b, "H": h, "total": b + h, "opposite": other}[name], bounds[edge])

    def test_ties_and_unknown_rank_are_distinct(self):
        c = _case(PARITY + [("B", "UNKNOWN", "H", 2), ("tie", "tie", "B", 1)], "LATE")
        result = concordance(c)
        self.assertEqual(result["rank_unknown"], 2)
        self.assertEqual(result["unknown_marginals"]["loss"], {"B": 2, "H": 0, "tie": 0})
        self.assertEqual(result["unknown_marginals"]["growth"], {"B": 0, "H": 2, "tie": 0})
        self.assertEqual(_ends(result, "total"), (1, 1))
        shares = result["shares"]
        self.assertEqual(shares["LOSS_GROWTH"]["denominator"], 6)
        self.assertEqual(shares["RANK_GROWTH"]["denominator"], 4)

    def test_no_strict_rank_comparison(self):
        result = concordance(_case([("B", "UNKNOWN", "B", 1), ("H", "tie", "B", 1)]))
        self.assertEqual(_ends(result, "total"), (0, 0))
        self.assertEqual(result["shares"]["RANK_GROWTH"]["status"], "UNKNOWN")
        self.assertIsNone(result["shares"]["RANK_GROWTH"]["share"])

    def test_consistent_one_way_totals_can_admit_no_joint_table(self):
        c = _case([("B", "B", "B", 1), ("H", "H", "H", 1)])
        c["counts"]["RANK_GROWTH"] = _case([("B", "B", "H", 1), ("H", "H", "B", 1)])["counts"]["RANK_GROWTH"]
        result = concordance(c)
        self.assertEqual(result["status"], "STOP")
        self.assertIs(result["feasible"], False)
        self.assertEqual(result["bounds"], {})

    def test_invalid_missing_rank_marginal_stops(self):
        c = _case([("B", "B", "B", 2), ("H", "UNKNOWN", "H", 1)])
        c["counts"]["LOSS_GROWTH"]["B"]["B"] = 1
        c["counts"]["LOSS_GROWTH"]["H"]["B"] = 1
        self.assertEqual(concordance(c)["status"], "STOP")

    def test_all_preserves_separate_period_constraints(self):
        strict = _case([PARITY[0], PARITY[3]])
        late = _case(PARITY[1:3], "LATE")
        pooled = _case(PARITY, "ALL")
        standalone = concordance(pooled)
        self.assertEqual(standalone["status"], "UNKNOWN")
        self.assertEqual(standalone["pooled_bounds"]["B"]["low"], 0)

        pooled["parts"] = {"STRICT": strict, "LATE": late}
        combined = concordance(pooled)
        self.assertEqual(_ends(combined, "B"), (1, 1))
        self.assertEqual(_ends(combined, "H"), (0, 0))
        self.assertEqual(combined["pooling_gap"]["B"], {"low_drop": 1, "high_raise": 0})
        self.assertEqual(set(combined["bounds"]["B"]["witnesses"]["low"]), {"STRICT", "LATE"})

        pooled["parts"]["LATE"] = _case(PARITY[:2], "LATE")
        self.assertEqual(concordance(pooled)["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
