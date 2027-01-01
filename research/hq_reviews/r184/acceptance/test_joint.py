from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app
from app import feed


def reply(s, mode):
    doc = app.template(s)
    doc["data"] = app.simulate(app.requested(s), mode)
    return doc


class Account(unittest.TestCase):
    def test_from_file(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            with patch.object(feed, "closing", side_effect=AssertionError):
                state = app.open_step(folder, feed.initial(), "B")
                self.assertEqual(state["scores"]["last_label_step"], 71)
                for k in ("sales", "buys"):
                    state = app.resume(folder)
                    self.assertEqual(app.stage(state), k)
                    app.commit_reply(folder, state, reply(state, "full"))
            state = app.resume(folder)
            doc = app.template(state)
            doc["data"] = feed.closing()
            del doc["data"]["next"]["marks"]["TEST_C"]
            with self.assertRaisesRegex(ValueError, "UNKNOWN"):
                app.commit_reply(folder, state, doc)
            self.assertFalse((folder / "closed").exists())
            self.assertEqual(app.stage(app.resume(folder)), "close")
            doc["data"] = feed.closing()
            app.commit_reply(folder, state, doc)
            final = app.resume(folder)["close"]["result"]
            self.assertEqual(
                (final["nav"], final["book"]["cash"], final["residual"]),
                (999693544, 138164508, 0),
            )
            self.assertTrue(final["breach10"])
            self.assertFalse(final["breach80"])
            with self.assertRaises(ValueError):
                app.advance(app.resume(folder), doc)
            b = app.load(folder / "closed" / "next.json")
            nxt = app.open_step(folder / "next", b, "B")
            self.assertEqual(
                (nxt["book"]["step"], nxt["book"]["old"]["TEST_C"]), (73, 33)
            )
            self.assertEqual(sum(-v[0] for v in app.requested(nxt).values()), 13)

    def test_separate_decisions(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            first = app.open_step(folder / "a", feed.initial(), "B")
            second = app.open_step(folder / "b", feed.initial(), "B")
            doc = reply(first, "half")
            with self.assertRaisesRegex(ValueError, "STOP"):
                app.commit_reply(folder / "b", second, doc)
            with self.assertRaisesRegex(ValueError, "STOP"):
                app.commit_reply(folder / "b", first, doc)
            self.assertEqual(app.stage(app.resume(folder / "b")), "sales")
            app.commit_reply(folder / "a", app.resume(folder / "a"), doc)
            self.assertEqual(app.stage(app.resume(folder / "a")), "buys")

    def test_bound(self):
        a = app.analyze(feed.initial())
        s = app.begin(a, "H")
        data = reply(s, "half")
        with self.assertRaisesRegex(ValueError, "STOP"):
            app.advance(app.begin(a, "B"), data)
        second = app.advance(s, data)
        g = second["sales"]["guard"]
        self.assertEqual(
            (g["status"], g["buys"], g["margin10_x10"]), ("BREACH", {}, -12997)
        )
        with self.assertRaisesRegex(ValueError, "STOP"):
            app.advance(second, {**app.template(second), "data": {"TEST_C": [1, 300]}})
        del data["data"]["TEST_B"]
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            app.advance(s, data)

    def test_custom(self):
        b = feed.initial()
        b["cash"] = 125 * feed.USD
        b["claims"] = {}
        b["old"] = {}
        state = app.begin(app.analyze(b), "M")
        self.assertEqual(app.requested(state), {})
        state = app.advance(state, reply(state, "none"))
        self.assertLessEqual(state["sales"]["guard"]["reserve"], b["cash"])
        state = app.advance(state, reply(state, "half"))
        c = feed.closing()
        end = app.advance(
            state,
            {
                **app.template(state),
                "data": dict(step=72, credits={}, dividends={}, next=c["next"]),
            },
        )
        self.assertEqual(end["close"]["result"]["residual"], 0)


if __name__ == "__main__":
    unittest.main()
