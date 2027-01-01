from pathlib import Path
from tempfile import TemporaryDirectory
import json, sys, subprocess, unittest

HERE = Path(__file__).resolve().parent
CLI = HERE.parents[3] / "tools/vkr.py"


def run(*args, ok=True):
    r = subprocess.run(
        [sys.executable, "-ISB", CLI, *args], text=True, capture_output=True
    )
    if (r.returncode == 0) != ok:
        raise AssertionError((args[0], r.stderr[:95]))
    return r.stdout if ok else r.stderr


def screen(root):
    return json.loads(run("show", root, "--json"))


class Owner(unittest.TestCase):
    def test_paired(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp) / "account"
            run("demo", d)
            for name in ("orders.html", "report.html"):
                self.assertEqual(
                    (d / name).read_bytes(), (HERE / "output" / name).read_bytes()
                )
            final = screen(d / "first")
            after = screen(d / "second")
            self.assertEqual(final["account"], after["account"])
            self.assertEqual(after["step"], 73)
            self.assertEqual(after["account"]["nav"], 1001414259)
            self.assertEqual(after["account"]["cash"], 207235223)
            self.assertIn("1 001,414259", run("trades", d / "first"))
            for k in ("repair", "buffer"):
                self.assertIn("73", run(k, "--book", d / "first/closed/next.json"))
            self.assertIn("1997", run("history", "--years", "5"))

    def test_manual(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp) / "book"
            run(
                "plan",
                d,
                "--model",
                "H",
                "--cash-usd",
                "800",
                "--position",
                "TEST_A=12",
                "--claim",
                "71/D/TEST_B=20.00",
            )
            self.assertEqual(screen(d)["account"]["nav"], 940000000)
            run("sales", d, "--simulate", "full")
            doc = Path(tmp) / "approved.json"
            run("template", d, "--out", doc)
            a = json.loads(doc.read_bytes())
            self.assertIn("UNKNOWN", run("buys", d, "--reply", doc, ok=False))
            a["reply"]["data"].update(a["orders"])
            key = next(iter(a["orders"]))
            qty, price = a["orders"][key]
            a["reply"]["data"][key] = [qty + 1, price]
            doc.write_text(json.dumps(a))
            self.assertIn("STOP", run("buys", d, "--reply", doc, ok=False))
            self.assertFalse((d / "buys.json").exists())
            a["reply"]["data"][key] = [qty - 1, price if qty > 1 else None]
            doc.write_text(json.dumps(a))
            run("buys", d, "--reply", doc)
            self.assertEqual(screen(d)["action"], "close")
            self.assertIn("STOP", run("close", d, "--sample", ok=False))
            self.assertFalse((d / "closed").exists())

    def test_block(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp) / "blocked"
            run("demo", work, "--sales", "half")
            d = work / "first"
            self.assertTrue(screen(d)["blocked"])
            run("buys", d, "--simulate", "full", ok=False)
            self.assertFalse((d / "buys.json").exists())
            run("skip", d)
            self.assertEqual(screen(d)["account"]["cash"], 770000000)
            run("close", d, "--sample")
            self.assertEqual(screen(d)["phase"], "close")
            self.assertIn("STOP", run("skip", d, ok=False))


if __name__ == "__main__":
    unittest.main()
