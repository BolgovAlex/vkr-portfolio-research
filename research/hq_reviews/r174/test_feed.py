import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feed


def event(name, **spec):
    return dict(
        event=name,
        unit=name,
        scope="IN",
        status="RUN",
        spec=spec,
        refs=["research/stage_close/s01/README.md"],
        why="Учебный пример",
    )


class Budget(unittest.TestCase):
    def test_error_repeat_and_reprice(self):
        a = event("a", method="markowitz", gamma=3, rule="monthly", fee_bp=3)
        b = event("b", method="markowitz", gamma=3, rule="monthly", fee_bp=10)
        rows = [
            dict(a, status="ERROR"),
            dict(a, event="again", status="REPEAT"),
            dict(a, event="old", status="FIXED", scope="OUT"),
            b,
        ]
        report = feed.budget({"sol_1": rows})
        self.assertEqual(report["events"], 4)
        self.assertEqual(report["policies"]["lower"], 2)
        self.assertEqual(report["rules"]["listed_upper"], 1)
        self.assertIsNone(report["policies"]["global_upper"])

    def test_partial(self):
        a = event("a", method="kelly", rule="monthly")
        b = event("b", method="kelly", rule="quarterly")
        c = event("c", method="kelly")
        d = dict(event("d", method="markowitz"), scope="MAYBE")
        r = feed.budget({"astra": [a, b, c, d]})
        self.assertEqual(r["policies"]["lower"], 2)
        self.assertEqual(r["rules"]["lower"], 2)
        self.assertEqual(r["policies"]["listed_upper"], 4)
        self.assertEqual(r["rules"]["status"], "UNKNOWN")

    def test_reject(self):
        a = event("a", method="markowitz", gamma=1)
        for group in (
            [a, a],
            [dict(a, status="REPEAT")],
            [dict(a, refs=["unknown"])],
            [a, dict(a, event="b", status="REPEAT", spec={"method": "kelly"})],
        ):
            with self.assertRaises(ValueError):
                feed.budget({"sol_2": group})

    def test_limit(self):
        rows = [
            event(str(g), method="markowitz", gamma=g, rule="monthly")
            for g in range(1, 26)
        ]
        self.assertEqual(
            feed.budget({"sol_1": rows[:24]})["policies"]["status"], "FULL"
        )
        self.assertEqual(feed.budget({"sol_1": rows})["policies"]["status"], "CONFLICT")

    def test_no_attempt(self):
        pack = [dict(event("a"), scope="OUT", status="TEST")]
        self.assertEqual(feed.budget({"sol_4": pack})["policies"]["lower"], 0)


if __name__ == "__main__":
    unittest.main()
