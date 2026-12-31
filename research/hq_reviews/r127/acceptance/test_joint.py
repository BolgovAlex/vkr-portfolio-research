import unittest

import joint


class JointTests(unittest.TestCase):
    def test_pareto(self):
        def calc(values):
            return joint.priority(
                [{"start": d, "missing": v} for d, v in enumerate(values)]
            )

        self.assertEqual(calc([1, 4])["months"], 1)
        self.assertEqual(calc([1, 3])["months"], 2)
        self.assertEqual(calc([1, 4])["worst_start"], 1)
        self.assertEqual(calc([0, 0])["months"], 0)

    def test_s02(self):
        sample = {
            "history": [
                {"ticker": "A", "estimates": {"old": {"reason": "OLD", "value": None}}}
            ]
        }
        extra = {"A": {"reason": "OK", "value": 0}}
        new = joint.attach(sample, extra)
        self.assertEqual(new["history"][0]["estimates"]["s02"]["value"], 0)
        self.assertNotIn("s02", sample["history"][0]["estimates"])
        for bad in (
            {"B": extra["A"]},
            {"A": {"reason": "OK", "value": None}},
            {"A": {"reason": "BAD", "value": 0}},
        ):
            with self.assertRaises(ValueError):
                joint.attach(sample, bad)

    def test_decision(self):
        rows = [
            {
                **dict.fromkeys(
                    (
                        "members",
                        "missing",
                        "exits",
                        "added",
                        "s02",
                        "any_full",
                        *(k + "_full" for k in joint.SOURCES),
                    ),
                    1,
                ),
                "start": i,
                "end": i + 1,
            }
            for i in range(60)
        ]
        self.assertEqual(joint.decision(61, rows)["last_end"], 60)
        with self.assertRaises(ValueError):
            joint.decision(60, rows)
        with self.assertRaises(ValueError):
            joint.decision(61, rows[:59])
        rows[10]["start"] = 3
        with self.assertRaises(ValueError):
            joint.decision(61, rows)

    def test_units_and_quote(self):
        anchor = "2020-01-31"
        days = ["2020-02-03", "2020-02-04"]
        base = {
            "security_id": "T",
            "anchor": anchor,
            "quote": "conditional_nominal_vendor_close",
            "price": 25,
            "date": days[0],
        }
        entry = {**base, "kind": "entry", "event": "no_recorded_event"}
        path = {
            **base,
            "kind": "path",
            "factor": 1,
            "cash_failure": False,
            "basis_failure": False,
        }
        records = [entry, path, {**path, "date": days[1], "cash_failure": True}]
        trial = joint.trace(anchor, "T", days, records, 25)
        self.assertEqual(
            (trial["complete"], trial["no_cash_flag"], trial["valued_cash_issue"]),
            (1, 0, 1),
        )
        self.assertEqual(joint.trace(anchor, "T", days, records[:2], 25)["complete"], 0)
        for damaged in (
            [entry, records[2]],
            [entry, {**path, "price": 26}, records[2]],
        ):
            trial = joint.trace(anchor, "T", days, damaged, 25)
            self.assertEqual((trial["complete"], trial["quotes"]), (0, 1))
        missing = joint.trace(anchor, "T", days, [entry, records[2]], 25)
        self.assertEqual((missing["rows"], missing["expected"]), (1, 2))
        invalid = joint.trace(
            anchor, "T", days, [entry, path, {**records[2], "basis_failure": True}], 25
        )
        self.assertEqual(
            (
                invalid["unit_quotes"],
                invalid["quotes"],
                invalid["valued"],
                invalid["complete"],
            ),
            (2, 1, 1, 0),
        )
        orphan = joint.trace(anchor, "T", days, records[1:], None)
        self.assertEqual(
            (orphan["rows"], orphan["quotes"], orphan["complete"]), (2, 0, 0)
        )
        for bad in (records + [entry], records + [{**path, "date": "2020-02-05"}]):
            with self.assertRaises(ValueError):
                joint.trace(anchor, "T", days, bad, 25)
        with self.assertRaises(ValueError):
            joint.trace(anchor, "T", days, records, 24)


if __name__ == "__main__":
    unittest.main()
