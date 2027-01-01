from pathlib import Path
import sys, unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r200 import feed as f


class Demonstration(unittest.TestCase):
    def test_prefix(self):
        def no_future(*args):
            raise AssertionError("раннее чтение закрытия")

        reader = f.previous._doc

        def early(key):
            self.assertIn(key, ("plan", "sales"))
            return reader(key)

        with (
            patch.object(f.previous, "_doc", early),
            patch.object(f, "read", no_future),
        ):
            self.assertIsNone(f.frame(f.sample("B", None, "plan"))["protection"])
            p = f.frame(f.sample("B", "full", "sales"))["protection"]
            self.assertEqual(p["reserve"], 582764777)
            self.assertEqual(p["buys"]["TEST_C"], 32)
            self.assertIsNone(
                f.frame(f.sample("B", "none", "sales"))["protection"]["ticket"]
            )
        self.assertEqual(p, f.frame(f.sample("B", "guard", "close"))["protection"])

    def test_paths(self):
        for m in f.MODELS:
            full = f.sample(m, "full", "close")
            final = f.sample(m, "guard", "close")
            self.assertEqual(
                full["close"]["reply"]["data"], final["close"]["reply"]["data"]
            )
            self.assertEqual(full["sales"], final["sales"])
            self.assertEqual(full["close"]["payments"], final["close"]["payments"])
            old = f.frame(full)["account"]
            new = f.frame(final)["account"]
            self.assertGreaterEqual(new["cash"], old["cash"])
            self.assertEqual(new["claims_total"], old["claims_total"])
            self.assertEqual(
                new["nav"] - old["nav"],
                new["cash"] - old["cash"] + new["equity"] - old["equity"],
            )
            if m == "B":
                self.assertEqual(new["nav"], 1001414259)
                self.assertEqual(new["cash"], 207235223)
            if m == "M":
                self.assertEqual(new, old)

    def test_format(self):
        p = dict(
            status="PASS",
            title="Касса",
            summary="Платеж учтен",
            metrics=[["Доступно", "20 USD"]],
            columns=["Этап"],
            rows=[["После платежа"]],
            note="TEST",
            facts={"cash": 20000000},
        )
        self.assertIs(f.validate_panel(p), p)
        with self.assertRaises(ValueError):
            f.validate_panel(dict(p, rows=[["А", "Б"]]))


if __name__ == "__main__":
    unittest.main()
