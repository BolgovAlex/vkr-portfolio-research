from pathlib import Path
import json, sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r210 import feed
from r210.acceptance import app, joint


class Joint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((Path(__file__).parent / "output/data.json").read_bytes())

    def test_primary(self):
        v = app.select(self.data, "B", 10, 0)
        self.assertEqual((v["summary"]["short"], v["summary"]["single"]), (4, 3))
        last = v["packets"][-1]
        self.assertEqual(
            (last["remaining"], last["max_one"], last["minimum"], last["released"]),
            (-424978762, 228378493, 2, 456756986),
        )
        self.assertTrue(all(p["sign"] and not p["funded"] for p in v["pairs"]))

    def test_buffer_has_own_basis(self):
        low, high = [app.select(self.data, "B", 10, x) for x in (25, 50)]
        self.assertEqual(low["packets"], high["packets"])
        self.assertTrue(all(not p["funded"] for p in low["pairs"]))
        self.assertTrue(all(p["both"] for p in high["pairs"]))

    def test_no_purchase_can_cover(self):
        self.assertEqual(
            sum(r["minimum"] is None for r in self.data["rows"] if r["bp"] == 500), 3
        )
        self.assertTrue(
            all(r["minimum"] == 0 for r in self.data["rows"] if r["bp"] == 0)
        )

    def test_nonminimum(self):
        p = next(x for x in feed.packets() if x["id"] == "B/2020-11-30")
        case = joint.cuts()["cases"][p["id"] + "/10"]
        case.update(
            quantities={"CUSIP.580135101": 3}, minimum=3, released=3 * case["max_one"]
        )
        with self.assertRaisesRegex(ValueError, "можно снять меньше"):
            joint.coverage(p, 10, case)


if __name__ == "__main__":
    unittest.main()
