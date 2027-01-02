import unittest
from unittest.mock import patch

from api import _events, _metrics, feed, risk, study


def _pct(value):
    return value * (feed.UNIT // 100)


def _case(name, values):
    n, copies = feed.SCHEMES[name]
    return {
        "id": name, "n": n, "copies": copies, "sets": feed.design(name),
        "books": {
            book: {"loss": [loss] * feed.WINDOWS, "dd": [dd] * feed.WINDOWS}
            for book, (loss, dd) in values.items()
        },
    }


class RiskTest(unittest.TestCase):
    def test_strict_opposition_and_hidden_for_both_schemes(self):
        values = {
            "H": (_pct(3), _pct(15)),
            "B": (_pct(5), _pct(40)),
            "M": (_pct(10), _pct(20)),
            "E": (_pct(10), _pct(20)),
        }
        fixtures = [_case(name, values) for name in feed.SCHEMES]
        with patch.object(feed, "cases", return_value=fixtures):
            output = study()
        for name, result in output["cases"].items():
            n = feed.SCHEMES[name][0]
            self.assertEqual(result["status"], "OK")
            self.assertEqual(
                result["books"]["B"],
                {"any_loss25": 0, "any_dd25": n, "hidden": n, "var25": 0, "es25": 0},
            )
            pair = result["pairs"]["B-M"]
            self.assertEqual(pair["own"], {"negative": n, "zero": 0, "positive": 0})
            self.assertEqual(pair["dd"], {"negative": 0, "zero": 0, "positive": n})
            self.assertEqual(pair["opposite"], n)
            self.assertEqual(result["pairs"]["M-E"]["opposite"], 0)
            self.assertEqual(result["hmb_strict"], 0)
        self.assertEqual(set(output), {"cases", "summary", "panel"})
        self.assertEqual(len(output["panel"]["rows"]), 4)

    def test_hmb_and_pair_opposition_respect_es_denominator(self):
        tol = feed.TOL
        for distance, hmb, opposite in ((tol, 0, 0), (tol + 1, 37, 37)):
            with self.subTest(distance=distance):
                case = _case("EVEN", {
                    "H": (0, _pct(21)),
                    "M": (distance, _pct(20)),
                    "B": (2 * distance, _pct(19)),
                    "E": (0, 0),
                })
                result = risk(case)
                self.assertEqual(result["hmb_strict"], hmb)
                self.assertEqual(result["pairs"]["H-M"]["opposite"], opposite)

    def test_exact_tail_weight_and_inclusive_band(self):
        selection = tuple(range(21))
        worst = _pct(25) + _pct(1) // 2
        losses = [worst, _pct(15), *([0] * 19)]
        drawdowns = [_pct(26), _pct(15), *([0] * 19)]
        highest, var, es, dd = _metrics((losses, drawdowns), selection)
        self.assertEqual(es, 21 * feed.LIMIT)
        self.assertEqual(var, _pct(15))
        self.assertEqual(
            _events(highest, var, es, dd),
            {"any_loss25": True, "any_dd25": True, "hidden": False, "var25": False, "es25": False},
        )
        near = feed.LIMIT + feed.TOL
        self.assertEqual(
            _events(near, near, 21 * near, near + 1),
            {"any_loss25": False, "any_dd25": True, "hidden": True, "var25": False, "es25": False},
        )

    def test_conflicting_strict_events_stop_inside_numerical_band(self):
        near = feed.LIMIT + feed.TOL
        values = dict.fromkeys(feed.BOOKS, (0, 0))
        values["B"] = (near + 1, near)
        result = risk(_case("EVEN", values))
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(set(result), {"status", "reason", "n"})

    def test_invalid_calendar_and_missing_row(self):
        c = _case("EVEN", dict.fromkeys(feed.BOOKS, (0, 0)))
        self.assertEqual(risk(dict(c, sets=(c["sets"][0],) * c["n"]))["status"], "STOP")
        del c["books"]["B"]["dd"]
        self.assertEqual(risk(c)["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
