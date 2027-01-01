"""Проверки границ утверждения и разбора счета из каталога"""

import sys, unittest
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r204 import feed, prepare
from r204.acceptance import app, joint


class Attribution(unittest.TestCase):
    def test_primary(self):
        rows = {c["id"]: joint.reconcile(c) for c in feed.cases()}
        self.assertEqual(
            [rows["M/" + r]["total"] for r in ("guard", "guard_half", "guard_none")],
            [619162, -2446557, -3984036],
        )
        self.assertEqual(sum(not x["no_ticket_unique"] for x in rows.values()), 8)
        self.assertEqual(sum(r["guarantee"] == "OUTSIDE" for r in rows.values()), 6)
        self.assertTrue(
            all(
                not y["breach10"] and not y["breach80"]
                for k, y in rows.items()
                if "/guard" in k
            )
        )

    def test_hidden(self):
        c = next(c for c in feed.cases() if c["id"] == "B/guard_half")
        b = app.audit(c)
        self.assertEqual([b["protection"], b["response"]], [-1650000, 1060000])
        c["approved"]["TEST_C"]["a"] = -200
        d = app.audit(app.anonymize(c))
        self.assertEqual((d["total"], d["after_gate"]), (-230602, -590000))
        self.assertIsNone(d["protection"])
        self.assertEqual(d["response_range"], [-7300000, 6710000])

    def test_missing(self):
        c = next(c for c in feed.cases() if c["id"] == "B/guard_none")
        del c["marks"]["TEST_C"]
        d = app.audit(app.anonymize(c))
        self.assertIsNone(d["total"])
        self.assertEqual(d["nav"], 1001019036)

    def test_folder(self):
        e = prepare.engine
        with TemporaryDirectory() as work:
            folder = Path(work) / "step"
            e.open_step(folder, e.feed.initial(), "B")
            with self.assertRaisesRegex(ValueError, "закрытый"):
                app.closed(folder)
            replies = [prepare.saved.sold("B", "full")["sales"]["reply"]]
            replies.extend(
                e.feed.read(HERE.parents[1] / "r200/shared" / (name + ".json"))["B"]
                for name in ("buys", "close")
            )
            for saved in replies:
                state = e.resume(folder)
                reply = e.template(state)
                reply["data"] = saved["data"]
                e.commit_reply(folder, state, reply)

            def snapshot():
                return {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}

            original = snapshot()
            d = app.audit(app.closed(folder))
            self.assertEqual(snapshot(), original)
            self.assertFalse(d["ticket"])
            self.assertIsNone(d["response"])
            self.assertEqual((d["nav"], d["total"]), (1001414259, -979259))


if __name__ == "__main__":
    unittest.main()
