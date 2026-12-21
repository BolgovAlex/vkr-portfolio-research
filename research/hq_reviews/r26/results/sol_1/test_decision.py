"""Авторские проверки допуска, причинности, NAV и архивного сравнения"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parent))
from checks import LockedInputs, compare_numbers
from decision import HOLDINGS, MARKS, STATE, Refusal, prepare


DAY = "2020-10-30"
WHEN = DAY + "T23:00:00+00:00"
EXECUTION = "2020-11-02"
PFE = "SYNTHETIC_OLD"


def fixture():
    state = dict(model="M", signal=DAY, nav_usd="103.625", settled_usd="100",
                 unsettled_usd="3.5", rights_usd="0.125")
    keys, marks = [], []
    for i, sid in enumerate(reversed([f"NEW_{i:02}" for i in range(16)]), 1):
        key = dict(signal=DAY, security_id=sid, active="1", ordinal=str(i))
        keys.append(key)
        marks.append(dict(
            **key, mark_usd="10.02", admission="CONDITIONAL", universe_status="PASS",
            nominal_mark_admitted="1", mark_status="conditional_nominal_close",
            signal_at_utc=WHEN, latest_anchor_published_at_utc=WHEN, next_session=EXECUTION,
            next_close_usd="8888", execution_status="unused",
        ))
    keys.append(dict(signal=DAY, security_id=PFE, active="0", ordinal=""))
    marks.append(dict(**keys[-1], admission="UNKNOWN", universe_status="PASS", mark_status="missing_anchor"))
    return dict(state=state, positions=[], inventory_complete=True, inventory_as_of_utc=WHEN,
                window=dict(signal=DAY, execution=EXECUTION, end="2020-11-30"), universe=keys, marks=marks)


def position(sid, shares):
    return dict(model="M", signal=DAY, security_id=sid, held_shares=shares, mark_usd="9999999")


def priced_exit(args):
    last = args["marks"][-1]
    key = args["universe"][-1]
    last.update({**args["marks"][0], **key, "mark_usd": "1.25"})


class PrepareTests(unittest.TestCase):
    def test_orders_inputs_by_rank_and_marks_from_current_sources(self):
        args = fixture()
        priced_exit(args)
        active = args["universe"][0]["security_id"]
        args["positions"] = [position(PFE, "4"), position(active, "2")]
        args["state"]["nav_usd"] = "128.665"
        result = prepare(**args)
        self.assertEqual(list(result.state), list(STATE))
        self.assertEqual([row["security_id"] for row in result.marks],
                         [row["security_id"] for row in args["universe"]])
        self.assertEqual(set(result.marks[0]), set(MARKS))
        self.assertEqual(set(result.holdings[0]), set(HOLDINGS))
        self.assertEqual((result.holdings[0]["held_shares"], result.holdings[0]["mark_usd"]), ("2", "10.02"))
        self.assertEqual((result.holdings[-1]["held_shares"], result.holdings[-1]["mark_usd"]), ("4", "1.25"))
        self.assertEqual((result.state["settled_usd"], result.state["unsettled_usd"], result.state["rights_usd"]),
                         ("100", "3.5", "0.125"))

    def test_inactive_zero_is_excluded_and_positive_requires_price(self):
        for rows in ([], [position(PFE, "0")]):
            args = fixture()
            args["positions"] = rows
            self.assertEqual(len(prepare(**args).holdings), 16)
        args["marks"].pop()
        self.assertEqual(len(prepare(**args).holdings), 16)
        args = fixture()
        args["positions"] = [position(PFE, "7")]
        with self.assertRaises(Refusal) as raised:
            prepare(**args)
        self.assertEqual((raised.exception.status, raised.exception.key), ("UNKNOWN", ("M", DAY, PFE)))

    def test_active_zero_cannot_use_an_unavailable_mark(self):
        args = fixture()
        removed = args["marks"].pop(0)
        with self.assertRaises(Refusal) as raised:
            prepare(**args)
        self.assertEqual((raised.exception.status, raised.exception.key),
                         ("UNKNOWN", ("M", DAY, removed["security_id"])))

    def test_unknown_inventory_and_unknown_quantity_do_not_mean_zero(self):
        args = fixture()
        args["inventory_complete"] = False
        with self.assertRaisesRegex(Refusal, "полнота") as raised:
            prepare(**args)
        self.assertEqual(raised.exception.status, "UNKNOWN")
        args["inventory_complete"] = True
        args["positions"] = [position(PFE, "")]
        with self.assertRaises(Refusal) as raised:
            prepare(**args)
        self.assertEqual((raised.exception.status, raised.exception.key), ("UNKNOWN", ("M", DAY, PFE)))

    def test_full_key_and_whole_positions(self):
        row = position(PFE, "0")
        cases = (
            ([row, row], "повтор"),
            ([{**row, "model": "H"}], "другой книги"),
            ([{**row, "signal": EXECUTION}], "другая дата"),
            ([{**row, "held_shares": "1/2"}], "целым"),
            ([{**row, "held_shares": "-1"}], "неотрицательным"),
            ([{**row, "security_id": "ALIEN"}], "вне сетки"),
        )
        for rows, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(Refusal, reason):
                prepare(**{**fixture(), "positions": rows})
        args = fixture()
        args["marks"].append(deepcopy(args["marks"][0]))
        with self.assertRaisesRegex(Refusal, "повтор ключа в отметки"):
            prepare(**args)

    def test_future_snapshot_anchor_and_calendars(self):
        future = "2020-10-30T23:00:01+00:00"
        with self.assertRaisesRegex(Refusal, "опись остатков недоступна"):
            prepare(**{**fixture(), "inventory_as_of_utc": future})
        for name, value, reason in (
            ("latest_anchor_published_at_utc", future, "публикация якоря позже"),
            ("signal_at_utc", future, "другом времени"),
            ("next_session", "2020-11-03", "другой следующей сессии"),
            ("signal", EXECUTION, "другая дата"),
        ):
            args = fixture()
            args["marks"][0][name] = value
            with self.subTest(name=name), self.assertRaisesRegex(Refusal, reason):
                prepare(**args)

    def test_unrelated_future_fields_are_not_transferred(self):
        args = fixture()
        baseline = prepare(**args)
        args["marks"][0]["next_close_usd"] = "0.01"
        args["marks"][0]["execution_status"] = "next_fill_changed"
        self.assertEqual(prepare(**args), baseline)

    def test_nav_is_exact_and_includes_pending_and_rights_once(self):
        args = fixture()
        prepare(**args)
        for incorrect in ("100", "103.625000000000001", "107.125"):
            args["state"]["nav_usd"] = incorrect
            with self.subTest(nav=incorrect), self.assertRaisesRegex(Refusal, "NAV"):
                prepare(**args)
        args["state"]["nav_usd"] = 103.625
        with self.assertRaisesRegex(Refusal, "точной записи"):
            prepare(**args)

    def test_rank_and_raw_status_must_agree_with_grid(self):
        args = fixture()
        args["marks"][0]["ordinal"] = "2"
        with self.assertRaisesRegex(Refusal, "порядком"):
            prepare(**args)
        args["marks"][0]["ordinal"] = "1"
        args["marks"][0]["nominal_mark_admitted"] = "0"
        with self.assertRaisesRegex(Refusal, "исходными признаками"):
            prepare(**args)


class ArchiveTests(unittest.TestCase):
    def test_control_comparison_detects_exact_one_digit_difference(self):
        expected = {("M",): {"model": "M", "price": "74.250"}}
        compare_numbers([{"model": "M", "price": "74.25"}], expected, ("model",), ("price",), "price")
        with self.assertRaisesRegex(Refusal, "отличается от сохраненного"):
            compare_numbers([{"model": "M", "price": "74.250000000000001"}], expected,
                            ("model",), ("price",), "price")

    def test_locked_inputs_are_checked_when_read(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            data = b"before"
            file = root / "source.csv"
            file.write_bytes(data)
            manifest = root / "manifest.json"
            payload = json.dumps({"sha256": {file.name: sha256(data).hexdigest()}}).encode()
            manifest.write_bytes(payload)
            inputs = LockedInputs(root, manifest, sha256(payload).hexdigest())
            self.assertFalse(inputs.verified)
            self.assertEqual(inputs.read(file.name), data)
            file.write_bytes(b"after")
            with self.assertRaisesRegex(Refusal, "SHA-256"):
                inputs.read(file.name)
            with self.assertRaisesRegex(Refusal, "вне описи"):
                inputs.read("unlisted.csv")


if __name__ == "__main__":
    unittest.main()
