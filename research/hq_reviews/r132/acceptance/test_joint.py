import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint as j


class Check(unittest.TestCase):
    def test_control_horizons(self):
        ref = json.loads((j.BASE / "summary.json").read_text())
        data = j.rows("sol_1", "control")
        j.controls(ref, data)
        data[-1]["nav"] = data[3]["nav"]
        with self.assertRaises(ValueError):
            j.controls(ref, data)

    def test_repeated_key(self):
        data = j.rows("astra", "books")
        with self.assertRaises(ValueError):
            j.index(data + [data[0]], "version", "book", "end")

    def test_missing_order(self):
        def read(role, name):
            data = j.read(j.RESULTS / role / "output" / (name + ".csv"))
            return data[:-1] if name == "orders" else data

        with patch.object(j, "rows", read), self.assertRaises(ValueError):
            j.lots()

    def test_lost_share(self):
        def read(role, name):
            data = j.read(j.RESULTS / role / "output" / (name + ".csv"))
            if name == "dates":
                data[1]["lost_all"] = "1"
            return data

        with patch.object(j, "rows", read), self.assertRaises(ValueError):
            j.lots()

    def test_wrong_sign(self):
        def read(role, name):
            data = j.read(j.RESULTS / role / "output" / (name + ".csv"))
            if name == "pairs":
                data[0]["positive"] = "1"
            return data

        with patch.object(j, "rows", read), self.assertRaises(ValueError):
            j.grid()


if __name__ == "__main__":
    unittest.main()
