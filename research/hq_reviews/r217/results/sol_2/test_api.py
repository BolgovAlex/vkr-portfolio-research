import unittest

from api import _aggregate, _leader, _read_book, feed, risk


def _pct(value):
    return value * (feed.UNIT // 100)


def _row(losses=(), drawdowns=()):
    row = {key: [0] * feed.WINDOWS for key in ("loss", "dd")}
    for key, values in (("loss", losses), ("dd", drawdowns)):
        for index, value in zip(feed.CALENDAR, values):
            row[key][index] = value
    return row


def _prepared(**rows):
    return {name: _read_book(rows.get(name, _row())) for name in feed.BOOKS}


class RiskTest(unittest.TestCase):
    def test_calendar_counts_hidden_windows_and_uses_each_own_tail(self):
        prepared = _prepared(
            H=_row((_pct(10), _pct(6)), (_pct(30), _pct(35))),
            M=_row((_pct(20), _pct(10)), (_pct(20), _pct(21))),
            B=_row((_pct(26), _pct(15)), (_pct(26), _pct(33))),
            E=_row((_pct(30), _pct(29)), (_pct(35), _pct(35))),
        )
        result = _aggregate(prepared, [feed.CALENDAR], 1)
        h = result["books"]["H"]
        self.assertEqual((h["any_loss25"], h["any_dd25"], h["hidden"]), (0, 1, 1))
        self.assertEqual(h["hidden_windows"], {"all": {"2": 1}, "without_any_loss": {"2": 1}})
        b = result["books"]["B"]
        self.assertEqual((b["any_loss25"], b["any_dd25"], b["hidden"]), (1, 1, 0))
        self.assertEqual(b["hidden_windows"], {"all": {"1": 1}, "without_any_loss": {}})
        self.assertEqual(result["hmb_strict"], 1)
        self.assertEqual(result["leaders"]["es"]["H"], 1)
        self.assertEqual(result["leaders"]["worst_dd"]["M"], 1)
        self.assertEqual(result["leaders"]["cross"]["H"]["M"], 1)
        self.assertEqual(result["leaders"]["different_strict"], 1)

    def test_tail_weight_and_inclusive_band(self):
        lim, tol = feed.LIMIT, feed.TOL
        prepared = _prepared(
            H=_row((lim + tol, lim), (lim + tol, lim)),
            M=_row((lim + tol + 1, lim + tol + 1), (lim + tol + 1, lim + tol + 1)),
            B=_row((_pct(26), _pct(15)), (_pct(26), _pct(15))),
        )
        result = _aggregate(prepared, [feed.CALENDAR], 1)["books"]
        h = result["H"]
        self.assertEqual(h["var25"]["zero"], 1)
        self.assertEqual(h["es25"]["zero"], 1)
        self.assertEqual(h["near_window25"], {"loss": 1, "dd": 1})
        self.assertEqual(h["exact_equal25"], {"var": 1, "es": 0, "loss_window": 1, "dd_window": 1})
        self.assertEqual((h["any_loss25"], h["any_dd25"]), (0, 0))
        self.assertEqual(result["M"]["var25"]["positive"], 1)
        self.assertEqual(result["M"]["es25"]["positive"], 1)
        self.assertEqual(result["B"]["var25"]["negative"], 1)
        self.assertEqual(result["B"]["es25"]["zero"], 1)
        self.assertEqual(result["B"]["exact_equal25"]["es"], 1)

    def test_leader_tie_uses_scaled_band_around_minimum(self):
        tol = feed.TOL
        values = {"H": 0, "B": 11 * tol + 1, "M": 11 * tol, "E": 22 * tol}
        self.assertEqual(_leader(values, 11), "tie")
        values["M"] += 1
        self.assertEqual(_leader(values, 11), "H")

    def test_empty_or_overlapping_family_stops(self):
        data = _prepared()
        with self.assertRaisesRegex(ValueError, "^STOP"):
            _aggregate(data, [(0,) * feed.SIZE], 1)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            _aggregate(data, [], 1)

    def test_missing_and_invalid_input_have_anonymous_status(self):
        self.assertEqual(risk({"books": {}})["status"], "UNKNOWN")
        invalid = {name: _row() for name in feed.BOOKS}
        invalid["H"]["dd"][0] = -1
        public = risk({"books": invalid})
        self.assertEqual(public["status"], "STOP")
        self.assertEqual(set(public), {"status", "reason", "n"})


if __name__ == "__main__":
    unittest.main()
