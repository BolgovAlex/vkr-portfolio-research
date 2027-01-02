import unittest, sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r220.acceptance import joint as j, app


class Results(unittest.TestCase):
    def setUp(self):
        self.parts = [j.load(role) for role in j.ROLES]

    def test_outcome(self):
        data = j.combine(self.parts)
        self.assertEqual(set(data["decision"]["practical_both"]), {"M-B", "H-B"})
        self.assertEqual(data["decision"]["practical_and_direct_both"], [])
        self.assertEqual(
            data["cases"]["STRICT"]["directions"]["B-M"]["direct"]["status"], "UNKNOWN"
        )
        self.assertGreater(float(data["whole"]["pairs"]["B-M"]["whole_2020_pct"]), 0)

    def test_year(self):
        self.parts[4]["bridge"]["pairs"]["B-M"]["fraction_2020_pct"] = "-16.26"
        with self.assertRaisesRegex(ValueError, "2020"):
            j.combine(self.parts)

    def test_reverse(self):
        rows = self.parts[1]["cases"]["STRICT"]["directions"]
        rows["M-B"]["year_pct"] = str(-float(rows["B-M"]["year_pct"]))
        with self.assertRaisesRegex(ValueError, "обратный"):
            j.combine(self.parts)

    def test_attribution(self):
        self.parts[3]["cases"]["STRICT"]["pairs"]["H-M"]["selection_usd"] = "0"
        with self.assertRaisesRegex(ValueError, "разложение"):
            j.combine(self.parts)

    def test_no_overwrite(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "us.html"
            app.save(path)
            self.assertIn("Четыре портфеля", path.read_text(encoding="utf-8"))
            path.write_bytes(b"old")
            with self.assertRaises(FileExistsError):
                app.save(path)
            self.assertEqual(path.read_bytes(), b"old")


if __name__ == "__main__":
    unittest.main()
