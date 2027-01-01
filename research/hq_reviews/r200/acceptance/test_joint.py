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

    def test_unavailable_next(self):
        for size in (7, 8):
            with self.subTest(active=size), TemporaryDirectory() as tmp:
                root = Path(tmp) / "account"
                run("plan", root, "--model", "B")
                run("sales", root, "--simulate", "full")
                run("buys", root, "--simulate", "full")
                doc = Path(tmp) / "close.json"
                run("template", root, "--out", doc)
                packet = json.loads(doc.read_bytes())
                sample = json.loads(
                    (HERE.parents[1] / "r184/shared/close.json").read_bytes()
                )
                sample["next"]["active"] = sample["next"]["active"][:size]
                packet["data"] = sample
                doc.write_text(json.dumps(packet))
                run("close", root, "--reply", doc)
                view = screen(root)
                self.assertEqual(view["account"]["nav"], 1001414259)
                self.assertEqual(view["action"], "hold" if size == 7 else "plan")
                self.assertEqual(
                    view["panels"]["sol_2"]["status"],
                    "UNKNOWN" if size == 7 else "PASS",
                )
                response = run(
                    "plan",
                    Path(tmp) / "next",
                    "--book",
                    root / "closed/next.json",
                    "--model",
                    "B",
                    ok=size == 8,
                )
                if size == 7:
                    self.assertIn("UNKNOWN", response)
                    self.assertNotIn("plan ", view["command"])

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
