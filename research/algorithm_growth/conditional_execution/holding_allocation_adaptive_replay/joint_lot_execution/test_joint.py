"""Проверки P37 только на искусственных входах."""

import json
import unittest
from datetime import UTC
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction as F
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd

from tools.s09.s04_economic_rights import RightsTape

from . import attribution, handoff, review, run
from .planning import forecasts
from .selection import (
    FEE,
    Buy,
    Forecast,
    SearchLimits,
    choose_winner,
    enumerate_buckets,
    select,
    worst_mask,
)


def selection_fixture():
    names = "ABCDEFGH"
    target = tuple(
        Buy(
            name,
            10000,
            D(106 if name == "G" else 105),
            int(name == "H"),
            1,
            int(name in "ABH"),
        )
        for name in names
    )
    gated = Forecast(
        (105, 105, 105, 105, 52.5, 52.5, 106, 105),
        (-11, -12, 4, 6, -3.5, -3.5, -26, 0),
        (0, 0, 0, 0, 0.5, 0.5, 0, 0),
    )
    forced = Forecast(
        (105, 105, 105, 105, 108, 108, 106, 105),
        (-11, -12, 4, 6, 11.5, 12.5, -26, 0),
        (0,) * 8,
    )
    return target, D(320), np.diag((9, 9, 1, 1, 1, 1, 9, 1)), gated, forced


def names(lots):
    return "".join(
        name for name, quantity in zip("ABCDEFGH", lots, strict=True) if quantity
    )


class SelectionTests(unittest.TestCase):
    def test_exact_reserve_pairs_and_limit_ablation(self):
        packages, receipt = select(*selection_fixture())
        self.assertEqual(
            {name: names(lots) for name, lots in packages.items()},
            {"J": "CDH", "M": "ABH", "S": "ABH", "F": "EFH"},
        )
        self.assertEqual(receipt["enumerated_vectors"], 21)
        self.assertEqual(receipt["paired_buckets"], 2)
        home = receipt["packages"]["J"]
        self.assertEqual(D(home["reserve_usd"]), D("315.0945"))
        self.assertEqual(home["limit_conditioned"]["expected_buys_usd"], 315)
        self.assertEqual(home["limit_conditioned"]["worst_gap_usd"], 21)
        self.assertEqual(home["limit_conditioned"]["worst_cancelled_id"], "B")
        focal = receipt["packages"]["F"]
        self.assertEqual(focal["full_execution"]["worst_gap_usd"], 34.5)
        self.assertEqual(focal["full_execution"]["worst_cancelled_id"], "F")
        self.assertEqual(focal["full_execution"]["expected_buys_usd"], 321)
        self.assertEqual(focal["limit_conditioned"]["worst_gap_usd"], 4)
        self.assertEqual(focal["limit_conditioned"]["expected_buys_usd"], 210)
        self.assertEqual(
            focal["limit_conditioned"]["expected_buys_after_worst_mask_usd"], 210
        )

    def test_control_lexicography_with_two_exact_reserves(self):
        old = selection_fixture()
        target, cash, covariance, _, _ = old
        # Вторая группа резерва сохраняет собственный ближайший контроль BGH
        altered = Forecast(
            (105, 105, 105, 105, 105, 105, 106, 105),
            (0, -6, 4, 0, 0, 0, 0, 0),
            (0,) * 8,
        )
        deviations = (-2, 2, 1, 6, 6, 6, 0, 0)
        covariance = np.outer(deviations, deviations)
        stats = {
            "allowance_cents": 600,
            "group_budget_cents": [20000, 10000],
            "visited_nodes": 0,
            "enumerated_vectors": 0,
            "cash_rejected": 0,
        }
        buckets = enumerate_buckets(target, cash, 30000, SearchLimits(), stats)
        self.assertEqual(
            {key: len(rows) for key, rows in buckets.items()},
            {(30000, D("315.0945")): 15, (30000, D("316.0948")): 6},
        )
        packs, receipt = select(target, cash, covariance, altered, altered)
        self.assertEqual(names(packs["S"]), "ABH")
        self.assertEqual(names(packs["J"]), "CGH")
        self.assertEqual(names(packs["M"]), "BGH")
        self.assertEqual(receipt["paired_buckets"], 2)

    def test_zero_budget_insufficient_cash_and_search_caps(self):
        blank = Forecast((), (), ())
        self.assertEqual(select((), D(0), [], blank, blank)[1]["status"], "zero_budget")
        buys, _, cov, gated, forced = selection_fixture()
        for cash, status in (
            (D(315), "empty_feasible_set"),
            (D("315.0945"), "selected"),
        ):
            with self.subTest(cash=cash):
                self.assertEqual(
                    select(buys, cash, cov, gated, forced)[1]["status"], status
                )
        for args, reason in (
            ({"nodes": 1}, "node_limit"),
            ({"vectors": 1}, "vector_limit"),
            ({"names": 5}, "name_limit"),
            ({"shifts": 1}, "support_work_limit"),
            ({"target": 20000}, "target_limit"),
        ):
            with self.subTest(reason=reason):
                packs, receipt = select(
                    *selection_fixture(), limits=SearchLimits(**args)
                )
                self.assertEqual(
                    (receipt["status"], receipt["reason"]), ("incomplete", reason)
                )
                self.assertFalse(receipt["complete"])
                self.assertEqual(len(set(packs.values())), 1)

    def test_s06_exact_boundary_and_independent_tail(self):
        buys = (Buy("A", 10000, D(100), 0, 1, 1), Buy("B", 10000, D(100), 1, 1, 1))
        returns = np.array([[0, 0.21], [0.21, 0]])
        gated, forced, boundary = forecasts(np.ones((23, 2)), returns, buys)
        self.assertEqual(boundary["exact_equal_pairs"], 2)
        self.assertEqual(gated.refusal, (0.5, 0.5))
        self.assertEqual(gated.gross, (50, 50))
        self.assertEqual(forced.refusal, (0, 0))
        for i in range(2):
            expected = []
            for first, tail in product(range(2), repeat=2):
                start, end = returns[first, i], returns[tail, i]
                p1 = 100 * (1 + start) ** (1 / 21)
                p22 = 100 * (1 + start) * (1 + end) ** (1 / 21)
                expected.append((p1 <= 100) * (p22 - p1 * float(1 + FEE)))
            self.assertAlmostEqual(gated.net[i], sum(expected) / 4, places=12)

    def test_worst_mask_and_ties(self):
        for d in product(range(-2, 3), repeat=5):
            direct = min([sum(d)] + [sum(d[:i] + d[i + 1 :]) for i in range(len(d))])
            self.assertEqual(worst_mask(d)[0], direct)
        self.assertEqual(worst_mask((1, 1, -3)), (-2, 0))
        self.assertEqual(worst_mask((0, -2)), (-2, None))
        score = 1.0
        high = (score, 1, D(10), (1,))
        tie = (score - 0.6e-9, 2, D(10), (2,))
        too_far = (score - 1.2e-9, 3, D(10), (3,))
        self.assertEqual(choose_winner([too_far, tie, high]), tie)
        self.assertEqual(
            choose_winner(
                [high, tie, (tie[0], 2, D(9), (3,)), (tie[0], 2, D(9), (2,))]
            )[-1],
            (2,),
        )


class AccountingTests(unittest.TestCase):
    def test_cohort_split_payment_open_rights_and_zero_buy(self):
        r = run
        execution = r.SECOND_EXEC
        terminal = r.TERMINAL
        end = {
            "date": terminal,
            "positions": {"C": 2, "D": 1, "H": 1, "K": 2},
            "settled_cash_usd": "237.8905",
            "unsettled_sales_usd": "0",
            "dividend_receivables_usd": "4.5",
            "marked_positions_usd": "388",
            "nav_usd": "630.3905",
        }
        marks = {"C": 56, "D": 108, "H": 106, "K": 31}
        event = r.SECOND_EXEC.replace(day=3)
        rows = [
            {
                "date": event,
                "security_id": "C",
                "opening_lots": 1,
                "split_ratio": 2,
                "cash_per_share_usd": "0",
                "payable_on": None,
            },
            {
                "date": event.replace(day=4),
                "security_id": "C",
                "opening_lots": 2,
                "split_ratio": 1,
                "cash_per_share_usd": ".5",
                "payable_on": terminal,
            },
            {
                "date": event,
                "security_id": "D",
                "opening_lots": 1,
                "split_ratio": 1,
                "cash_per_share_usd": "1.5",
                "payable_on": terminal.replace(month=9, day=1),
            },
        ]
        sale = (execution, "X", -1, 50, D(".015"))

        def basket(point, names, rights):
            fills = [sale, *((execution, key, 1, 105, D(".0315")) for key in names)]
            return attribution.cohort(
                {"daily": [point], "fills": fills, "dated_rights": rights},
                marks,
                execution,
            )

        left = basket(end, "CDH", rows)
        self.assertEqual(left["terminal_lots"]["C"], 2)
        self.assertEqual(left["payments_on_bought_lots_usd"], 1)
        self.assertEqual(left["receivables_on_bought_lots_usd"], F("1.5"))
        f = {
            **end,
            "positions": {"H": 1, "K": 2},
            "settled_cash_usd": "446.9535",
            "dividend_receivables_usd": "3",
            "marked_positions_usd": "168",
            "nav_usd": "617.9535",
        }
        with_h = basket(f, "H", [])
        comparison = attribution.compare(end, f, left, with_h, "615")
        self.assertEqual(comparison["nav_delta_usd"], F("12.437"))
        self.assertEqual(comparison["composition_usd"], F("3.5"))
        self.assertEqual(comparison["volume_usd"], F("8.937"))
        flat = {
            **f,
            "positions": {"K": 2},
            "settled_cash_usd": "551.985",
            "marked_positions_usd": "62",
            "nav_usd": "616.985",
        }
        comparison = attribution.compare(end, flat, left, basket(flat, "", []), "615")
        self.assertEqual(comparison["nav_delta_usd"], F("13.4055"))
        self.assertIsNone(comparison["composition_usd"])
        self.assertIsNone(comparison["volume_usd"])


PROFILE = {
    "var_confidence": 0.99,
    "annual_loss_limit": 0.10,
    "drawdown_limit": 0.15,
    "drawdown_breach_budget": 0.05,
    "annual_volatility_limit": 0.15,
}


def artificial_archive(mutation=None, cutoff=None):
    dates = (run.FIRST, run.FIRST_EXEC, run.SECOND, run.SECOND_EXEC, run.TERMINAL)
    clocks = {day: pd.Timestamp(day, tz=UTC) + pd.Timedelta(hours=21) for day in dates}
    ids = ("A", "B")
    index = pd.MultiIndex.from_product(
        [pd.DatetimeIndex(dates), ids], names=["date", "security_id"]
    )
    marks = pd.DataFrame({run.MARK: 100.0, "quote_status": "nominal"}, index=index)
    signals = {
        day: pd.DataFrame(
            {
                "security_id": ids,
                "close_nominal_candidate_usd": [100.0, 100.0],
                "signal_date": pd.Timestamp(day),
                "next_scheduled_session": pd.Timestamp(execution),
                "signal_at_utc": clocks[day],
            }
        )
        for day, execution in run.EXECUTIONS.items()
    }
    events, halts = {}, set()
    trades = {(day, key) for day in dates for key in ids}
    if cutoff is not None:
        execution = run.EXECUTIONS[cutoff]
        if mutation == "out_of_roster":
            extra = (
                signals[cutoff]
                .iloc[[0]]
                .assign(
                    security_id="OUT_OF_ROSTER",
                    close_nominal_candidate_usd=np.nan,
                )
            )
            signals[cutoff] = pd.concat([signals[cutoff], extra], ignore_index=True)
        if mutation == "prices":
            marks.loc[(pd.Timestamp(execution), "A"), run.MARK] = 106
        if mutation == "statuses":
            halts.add((execution, "A"))
        if mutation == "events":
            ex = run.SECOND if cutoff == run.FIRST else run.TERMINAL
            events[ex] = {
                "A": SimpleNamespace(
                    security_id="A",
                    cash_failure=False,
                    basis_failure=False,
                    event_status="synthetic",
                    split_ratio=1,
                    cash_usd=D(2),
                    payable_on=pd.Timestamp(run.TERMINAL),
                    event_evidence="Synthetic cash event",
                    event_type="dividends",
                )
            }

    ledger = run.GATE.replay.ENGINE.ledger
    instruments = [ledger.Instrument(key, key) for key in ids]
    tape = (
        marks,
        events,
        signals,
        clocks,
        {run.FIRST_EXEC: run.SECOND, run.SECOND_EXEC: run.TERMINAL},
        {},
        halts,
        trades,
        instruments,
        {},
    )
    settings = {
        "initial_capital_usd": "100000",
        "commission_bps_per_side": 3,
        "limit_band": "0.05",
        "first_session": str(run.FIRST),
    }
    config = {
        "selection_paths": 768,
        "evaluation_paths": 4096,
        "max_equity_fraction": 0.2,
        "max_name_fraction": 0.2,
    }
    policy = {
        "fraction": ".75",
        "target_equity_cap": ".2",
        "min_group_names": 1,
        "min_group_marked_usd": ".01",
        "design_paths": 768,
        "independent_paths": 4096,
        "encoding_tolerance": "1e-20",
    }
    seed_days = {
        day: run.SEEDS[str(day)]["independent_start"] for day in run.EXECUTIONS
    }
    return run.Archive(
        tape,
        settings,
        {day: (ids, np.ones((23, len(ids)))) for day in run.EXECUTIONS},
        RightsTape(),
        config,
        {},
        PROFILE,
        (1, 0),
        {day: run.SEEDS[str(day)]["design"] for day in run.EXECUTIONS},
        seed_days,
        policy,
    )


def synthetic_design(window, _rule, config, seed, _retries):
    names, history = window
    exposure = 0.00201 if seed == run.SEEDS[str(run.FIRST)]["design"] else 0.00501
    return (
        names,
        history,
        np.array([[0, 0.01], [0.01, 0]]),
        np.zeros((2, 2)),
        {"equal": np.full(len(names), exposure)},
        np.zeros((config["selection_paths"], 2, len(names))),
        str(seed),
    )


class StagedTests(unittest.TestCase):
    def repeat(self, mutation=None, cutoff=None):
        archive = artificial_archive(mutation, cutoff)

        def synthetic_independent(
            names, _history, _law, covariance, states, profile, _config, _seed
        ):
            return run.GATE.assess(
                np.zeros((4096, 2, len(names))), names, covariance, states, profile
            )

        with (
            TemporaryDirectory() as directory,
            localcontext() as money,
            patch.multiple(
                run.p19.cash_prefix,
                FIRST=run.FIRST,
                SECOND=run.SECOND,
                END=run.TERMINAL,
                EXECUTIONS=run.EXECUTIONS,
            ),
            patch.multiple(
                run.GATE, ORIGIN=run.FIRST, independent_assess=synthetic_independent
            ),
            patch.object(
                run.p19.cash_prefix.DEVELOPMENT,
                "active_independent_assess",
                synthetic_independent,
            ),
            patch.object(
                run.p19.ANNUAL.year, "retry_certified_design", synthetic_design
            ),
            patch.object(
                run.p19,
                "verify_draws",
                lambda seed, other, *_: {"design": seed, "risk": other},
            ),
        ):
            money.prec = 40
            root = Path(directory)
            identity = handoff.code_identity()
            out = root / "frozen"
            out.mkdir()
            seen = []

            def read_tape(boundary):
                seen.append(boundary)
                if boundary > run.FIRST:
                    self.assertTrue((out / "first-decision.json").is_file())
                if boundary > run.SECOND:
                    self.assertTrue((out / "second-decision.json").is_file())
                    self.assertTrue((out / "second-admission.json").is_file())
                return archive.through(boundary)

            handoff.start_attempt(out, identity, "freeze")
            draft = run.run_stages(read_tape, out, identity)
            handoff.write_receipt(out, "result", draft)
            self.assertEqual(seen, [run.FIRST, run.SECOND])
            self.assertEqual(draft["status"], handoff.AWAITING_REVIEW)
            frozen = out
            receipt = root / "review.json"
            receipt.write_bytes(
                handoff.payload(review.reproduce_decision(frozen, identity))
            )

            out = root / "resume"
            out.mkdir()
            handoff.start_attempt(out, identity, "resume")
            result = run.run_stages(
                read_tape, out, identity, reviewed=(frozen, receipt)
            )
            self.assertEqual(
                seen, [run.FIRST, run.SECOND, run.FIRST, run.SECOND, run.TERMINAL]
            )
            self.assertEqual(result["status"], "complete")
            books = list(out.glob("book-*.json"))
            self.assertEqual(len(books), 1)
            common = json.loads((out / "common-book.json").read_bytes())
            book = json.loads(books[0].read_bytes())
            return result, common, book

    def test_separate_price_status_event_migrations_after_each_cutoff(self):
        clean, prefix, clean_book = self.repeat()
        self.assertTrue(
            all(not row["different_execution"] for row in clean["comparisons"].values())
        )
        self.assertEqual(len(set(clean["book_sha256_by_role"].values())), 1)
        for cutoff, mutation in product(
            (run.FIRST, run.SECOND), ("prices", "statuses", "events")
        ):
            with self.subTest(cutoff=cutoff, mutation=mutation):
                changed, changed_prefix, changed_book = self.repeat(mutation, cutoff)
                self.assertEqual(
                    changed["first_decision_sha256"], clean["first_decision_sha256"]
                )
                if cutoff == run.FIRST:
                    self.assertEqual(changed_prefix["daily"][0], prefix["daily"][0])
                    self.assertNotEqual(changed_prefix, prefix)
                else:
                    self.assertEqual(
                        changed["second_decision_sha256"],
                        clean["second_decision_sha256"],
                    )
                    self.assertEqual(changed_prefix, prefix)
                self.assertNotEqual(changed_book["daily"][-1], clean_book["daily"][-1])

    def test_keeper_returns_only_requested_prefix(self):
        boundaries = (run.FIRST, run.SECOND, run.TERMINAL)
        with run.archive_feed(artificial_archive, boundaries=boundaries) as read_tape:
            for boundary in boundaries:
                view = read_tape(boundary)
                self.assertEqual(max(view.tape[3]), boundary)
                self.assertEqual(
                    view.tape[0].index.get_level_values("date").max().date(), boundary
                )
                self.assertTrue(all(day <= boundary for day in view.tape[2]))
                self.assertTrue(all(day <= boundary for day, _ in view.tape[7]))

    def test_unused_missing_signal_price(self):
        clean, _, clean_book = self.repeat()
        changed, _, changed_book = self.repeat("out_of_roster", run.FIRST)
        self.assertEqual(
            changed["first_decision_sha256"], clean["first_decision_sha256"]
        )
        self.assertEqual(changed_book, clean_book)
        with self.assertRaisesRegex(ValueError, "2021-06-30 A"):
            run.relevant_prices(run.FIRST, ("A",), {}, {"A": D("NaN")})


if __name__ == "__main__":
    unittest.main()
