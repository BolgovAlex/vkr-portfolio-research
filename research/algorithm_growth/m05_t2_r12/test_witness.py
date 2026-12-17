import unittest
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pandas as pd

from ledger_witness import MARK, build_witness


@dataclass
class RightsTape:
    spin_offs: dict = field(default_factory=dict)
    split_fractions: dict = field(default_factory=dict)
    valuation_only: frozenset = frozenset()

    @property
    def locked_ids(self):
        return {grant.child for grant in self.spin_offs.values()} | set(
            self.split_fractions.values()
        )


@dataclass
class LockedDividendTape:
    economic_tape: RightsTape
    dividends: tuple


def event(split=1, cash=0, due=None):
    return SimpleNamespace(
        split_ratio=split,
        cash_usd=cash,
        payable_on=due,
        basis_failure=False,
        cash_failure=False,
        event_type="splits" if split != 1 else "dividends",
        event_evidence="issuer",
        event_status="verified",
    )


def tape(first, last, decisions):
    days = [
        date.fromisoformat(first) + timedelta(days=offset) for offset in range(252)
    ] + [date.fromisoformat(last)]
    index = pd.MultiIndex.from_product(
        [pd.DatetimeIndex(days), ["parent", "spin", "fraction", "shadow", "other"]],
        names=["date", "security_id"],
    )
    marks = pd.DataFrame({MARK: 9.5}, index=index)
    marks.loc[(pd.Timestamp(days[3]), "shadow"), MARK] = 0.37
    signals = {
        days[offset]: pd.DataFrame({"next_scheduled_session": [days[offset + 1]]})
        for offset in range(0, 2 * decisions, 2)
    }
    trace = {
        "decisions": {day.isoformat(): {} for day in signals},
        "daily_common": [{"date": day.isoformat()} for day in days],
        "fills_common": [
            [days[1].isoformat(), "parent", "3", "9.5", "0.00855"],
            [days[-1].isoformat(), "parent", "-1", "9.5", "0.00285"],
        ],
        "stop": None,
    }
    inputs = (
        marks,
        {days[4]: {"parent": event(split=0.5)}},
        signals,
        dict.fromkeys(days),
        {days[-1]: days[-1] + timedelta(days=2)},
    )
    return inputs, days, trace


class WitnessTest(unittest.TestCase):
    def test_early_layers_preserve_split_and_locked_cash_alias(self):
        for first, last in (
            ("2017-03-31", "2018-04-03"),
            ("2018-04-30", "2019-05-01"),
        ):
            with self.subTest(first=first):
                inputs, days, trace = tape(first, last, 13)
                tape_rights = RightsTape(
                    {
                        (days[2], "parent"): SimpleNamespace(
                            child="spin", numerator=1, denominator=1
                        ),
                        (days[3], "spin"): SimpleNamespace(
                            child="shadow", numerator=1, denominator=1
                        ),
                    },
                    {(days[4], "parent"): "fraction"},
                )
                term = SimpleNamespace(
                    ex_date=days[3],
                    pay_date=days[8],
                    child="spin",
                    alias="shadow",
                    amount_usd=Decimal("0.30"),
                    source="issuer",
                )
                wire = build_witness(inputs, LockedDividendTape(tape_rights, (term,)), trace)
                self.assertEqual(wire["rights_type"], "LockedDividendTape")
                self.assertEqual(wire["locked_ids"], ["fraction", "shadow", "spin"])
                self.assertEqual(wire["locked_dividends"][0]["amount_usd"], "0.30")
                self.assertEqual(wire["daily_marks"][days[3].isoformat()]["shadow"], "0.37")
                self.assertEqual(wire["spin_offs"][1]["parent"], "spin")
                self.assertEqual(wire["split_fractions"][0]["child"], "fraction")
                self.assertEqual(wire["events"][0]["split_ratio"], "0.5")
                self.assertEqual(wire["scheduled_exec"][first], days[1].isoformat())
                self.assertEqual(len(wire["daily_marks"]), 253)
                self.assertEqual(wire["terminal_marks"], wire["daily_marks"][last])
                self.assertNotIn("other", wire["terminal_marks"])
                self.assertEqual(wire["releases"][last], inputs[4][days[-1]].isoformat())

    def test_late_layer_uses_normal_receivables_and_valuation_only_marks(self):
        inputs, days, trace = tape("2020-12-31", "2021-12-31", 12)
        inputs[1][days[6]] = {"parent": event(cash=0.39, due="2022-01-03")}
        wire = build_witness(
            inputs, RightsTape(valuation_only=frozenset({(days[4], "parent")})), trace
        )
        self.assertEqual(wire["rights_type"], "RightsTape")
        self.assertEqual(wire["locked_dividends"], [])
        self.assertEqual(wire["spin_offs"], [])
        self.assertEqual(wire["valuation_only"], [(days[4].isoformat(), "parent")])
        self.assertEqual(wire["events"][1]["cash_usd"], "0.39")
        self.assertEqual(wire["events"][1]["payable_on"], "2022-01-03")
        self.assertEqual(len(wire["scheduled_exec"]), 12)

    def test_foreign_window_wrong_rights_and_incomplete_trace_rejected(self):
        rights = RightsTape()
        inputs, _, trace = tape("2020-12-30", "2021-12-31", 12)
        with self.assertRaisesRegex(ValueError, "Чужой календарь"):
            build_witness(inputs, rights, trace)

        inputs, _, trace = tape("2020-12-31", "2021-12-31", 12)
        with self.assertRaisesRegex(ValueError, "тип прав"):
            build_witness(inputs, LockedDividendTape(rights, ()), trace)
        trace["daily_common"].pop()
        with self.assertRaisesRegex(ValueError, "Календарь полной трассы"):
            build_witness(inputs, rights, trace)


if __name__ == "__main__":
    unittest.main()
