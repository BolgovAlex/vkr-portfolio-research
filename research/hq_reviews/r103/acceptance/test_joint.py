import unittest

import demo
import joint


class Integration(unittest.TestCase):
    def setUp(self):
        self.signal = next(demo.tape("test_signal.csv"))
        self.after = next(demo.tape("test_later.csv"))

    def test_isolation(self):
        initial = demo.start()
        _, first = demo.move(initial, self.signal, self.after, "H")
        _, alt = demo.move(initial, self.signal, dict(self.after, price_a=1002), "H")
        for key in ("target", "submitted", "reserve"):
            self.assertEqual(first[key], alt[key])
        self.assertEqual(first["filled"], (1000, 0))
        self.assertEqual(alt["filled"], (0, 0))

    def test_previous_owner(self):
        initial = demo.start(500000, (60, 80))
        months = dict(self.after, unit_a=250000, unit_b=100000)
        state, detail = demo.move(initial, self.signal, months, "H")
        self.assertEqual(detail["earned"], 23000000)
        self.assertEqual(state["cash"], 500000)
        self.assertGreater(state["sale"], 0)
        self.assertEqual(state["right"], 23000000)
        self.assertEqual(initial, demo.start(500000, (60, 80)))

    def test_tied_cash(self):
        state = demo.start(10000000, (0, 100))
        _, step = demo.move(state, self.signal, self.after, "H")
        self.assertGreater(step["target"][0], 0)
        self.assertEqual(step["submitted"], (0, -100))

    def test_model_switch(self):
        signal = dict(self.signal, h="ND", b="DU")
        old = demo.start(90_000_000_000, (1000, 0))
        self.assertEqual(
            [demo.move(old, signal, self.after, m)[1]["target"] for m in "HBM"],
            [(1000, 0), (0, 500), (750, 0)],
        )

    def test_year(self):
        for model in "HBM":
            sequence = list(demo.simulate(model))
            for i in range(11, 299, 12):
                state = demo.account.load_state(
                    demo.account.save_state(sequence[i][-1])
                )
                old, signal, after, detail, expected = sequence[i + 1]
                self.assertEqual(old, state)
                self.assertEqual(
                    demo.move(state, signal, after, model), (expected, detail)
                )

    def test_missing(self):
        for key in ("price_a", "unit_b"):
            with self.assertRaisesRegex(ValueError, "UNKNOWN"):
                demo.move(demo.start(), self.signal, {**self.after, key: None}, "H")

    def test_clashing_month(self):
        with self.assertRaisesRegex(ValueError, "STOP"):
            demo.move(demo.start(), self.signal, dict(self.after, month="1997-02"), "H")

    def test_prior_example(self):
        z = {("a", "first")}
        self.assertIsNone(joint.src.common(z, [z] * 60))
        self.assertEqual(z, joint.src.common(z, [z] * 60 + [set()]))
        self.assertEqual(set(), joint.src.common(z, [z] * 59 + [{("a", "second")}, z]))

    def test_selected_month(self):
        state = demo.start(90_000_000_000, (1000, 0))
        single = list(demo.simulate("M", state, "1997-03", "1997-03"))
        self.assertEqual(len(single), 1)
        self.assertEqual(single[0][0], state)
        self.assertEqual(single[0][3]["target"], (750, 500))
        multi = list(demo.simulate("M", state, "1997-04", "1997-03"))
        self.assertEqual(multi[1][0], single[0][-1])

    def test_command(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch

        output = StringIO()
        with (
            patch(
                "sys.argv",
                [
                    "demo",
                    "--model",
                    "M",
                    "--month",
                    "1997-03",
                    "--at-signal",
                    "--cash-usd",
                    "90000",
                    "--positions",
                    "1000",
                    "0",
                ],
            ),
            redirect_stdout(output),
        ):
            demo.main()
        for text in (
            "было 1000 цель 750",
            "До решения, USD 100000,000000",
            "+0,10% (10 б.п.)",
        ):
            self.assertIn(text, output.getvalue())
