"""Авторские проверки границы 2019 и условного продолжения R178"""

from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r178 import feed
from r178.results.sol_4.api import bridge, study


def _period(start, end, months, opening, closing, phase, substitutions=(0, 0)):
    legs = (
        feed.Leg(
            book=book, start=start, end=end, months=months, opening=Fraction(begin),
            closing=Fraction(finish), ready=0, active=0, substitutions=count, fees=None,
            exits=None, phase=phase,
        )
        for book, begin, finish, count in zip("HM", opening, closing, substitutions, strict=True)
    )
    return feed.Period(*legs)


def _toy_horizons():
    short = tuple(
        _period(f"{year-1}-12-31", f"{year}-12-31", 12, (100, 100), (100, 100), "STRICT")
        for year in range(1997, 2019)
    )
    june = _period("2018-12-31", "2019-06-28", 6, (100, 100), (120, 90), "STRICT")
    annual = _period("2018-12-31", "2019-12-31", 12, (100, 100), (105, 105), "FLAT", (2, 1))
    after = _period("2019-12-31", "2020-12-31", 12, (105, 105), (110, 105), "FLAT")
    last = _period("2020-12-31", "2021-12-31", 12, (110, 105), (110, 110), "FLAT")
    return short, (*short, june), (*short, annual, after, last)


class TestBridge(unittest.TestCase):
    def test_june_stitch_and_tie(self):
        short, main, flat = _toy_horizons()
        result = bridge(short, main, flat)
        _, first, second, _, _ = result["parts"]
        self.assertEqual((first["end"], second["start"]), ("2019-06-28", "2019-06-28"))
        self.assertEqual((first["months"], second["months"]), (6, 6))
        self.assertEqual((first["ratio"], second["ratio"]), ((4, 3), (3, 4)))
        self.assertEqual(Fraction(*first["ratio"]) * Fraction(*second["ratio"]), flat[22].ratio)
        self.assertEqual((first["phase"], second["phase"]), ("STRICT", "FLAT"))
        self.assertEqual((second["left_substitutions"], second["right_substitutions"]), (2, 1))
        self.assertEqual(result["observed"], (4, 3))
        self.assertEqual(result["suffix"], result["tie"])
        self.assertEqual(result["extended"], (1, 1))

    def test_year_without_new_substitution_stays_conditional(self):
        result = bridge(*_toy_horizons())
        year_2020 = result["parts"][3]
        self.assertEqual(year_2020["phase"], "FLAT")
        self.assertEqual((year_2020["left_substitutions"], year_2020["right_substitutions"]), (0, 0))
        self.assertEqual(year_2020["ratio"], (22, 21))

    def test_rejects_broken_capital_carry_or_wrong_half_end(self):
        short, main, flat = _toy_horizons()
        broken = replace(flat[23], left=replace(flat[23].left, opening=Fraction(106)))
        wrong_end = replace(
            main[-1], left=replace(main[-1].left, end="2019-06-27"),
            right=replace(main[-1].right, end="2019-06-27"),
        )
        with self.assertRaises(ValueError):
            bridge(short, main, (*flat[:23], broken, flat[-1]))
        with self.assertRaises(ValueError):
            bridge(short, (*main[:-1], wrong_end), flat)

    def test_close_to_tie_remains_strict(self):
        short, main, flat = _toy_horizons()
        last = replace(flat[-1], left=replace(flat[-1].left, closing=110 * Fraction(10**18 + 1, 10**18)))
        exact = Fraction(*bridge(short, main, (*flat[:-1], last))["extended"])
        self.assertEqual(exact, Fraction(10**18 + 1, 10**18))
        self.assertEqual(feed.log_bp(exact), "0.00000000")
        self.assertEqual(feed.sign(exact), 1)

    def test_published_comparisons_and_key_number(self):
        result = study()
        self.assertEqual([(case["pair"], case["horizon"]) for case in result["cases"]],
                         [(pair, 300) for pair in feed.PAIRS])
        hm = result["cases"][0]["result"]
        self.assertEqual(
            [feed.log_bp(Fraction(*hm[key])) for key in ("observed", "suffix", "extended")],
            ["290.89383351", "185.59799419", "476.49182770"],
        )
        for effect in result["effects"]:
            self.assertEqual(effect["sign_264"], effect["sign_270"])
            self.assertEqual(effect["sign_270"], effect["sign_300"])


if __name__ == "__main__":
    unittest.main()
