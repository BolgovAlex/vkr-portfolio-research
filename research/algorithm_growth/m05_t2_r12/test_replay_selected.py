import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import replay_selected as runner


BASE = Path("/synthetic-base")
ADAPTER = "a" * 40
PROTOCOL = "b" * 64
ORIGIN = "2020-12-31"
TERMINAL = "2021-12-31"
KEY = ORIGIN + "/0/kelly/pair_24"


def digest(value):
    return sha256(runner.trace_bytes(value)).hexdigest()


def synthetic_plan(origin=ORIGIN, terminal=TERMINAL):
    return {
        "origin": origin,
        "terminal": terminal,
        "profiles": {"conservative": {"confidence": "99/100"}, "moderate": {}},
        "methods": ["kelly", "markowitz"],
        "ceiling_percent": [0, 20, 40],
        "regimes": [0, 1, 2],
        "access": {"base": [], "pair_12": [1, 2], "pair_24": [2, 4]},
    }


def target_for(key=KEY, trace_sha="c" * 64, terminal=TERMINAL):
    return runner.Target(
        1,
        "P",
        key,
        trace_sha,
        {
            "protocol_sha256": PROTOCOL,
            "mode": 0,
            "masks": {
                "base": {"dates": [], "keys": 0},
                "pair_12": {"dates": ["2021-02-01", "2021-03-01"], "keys": 2},
                "pair_24": {"dates": ["2021-03-01", "2021-05-03"], "keys": 2},
            },
            "common_issue_ids_sha256": digest(["common"]),
        },
        {
            "last_mark": terminal,
            "marks": 253,
            "signals": 12,
            "nav_usd": "99500",
            "retained_equity_usd": "10000",
            "fees_usd": "3",
        },
    )


def synthetic_tape():
    february, march, may = map(
        date.fromisoformat, ("2021-02-01", "2021-03-01", "2021-05-03")
    )
    trade = {
        (february, "common"),
        (march, "common"),
        (may, "common"),
        (march, "other"),
    }
    return (*tuple(object() for _ in range(7)), trade)


class RoutingTest(unittest.TestCase):
    def test_exact_conservative_twenty_restriction_preserves_source_digest(self):
        cases = (
            (ORIGIN, TERMINAL, {}),
            (
                "2018-04-30",
                "2019-05-01",
                {
                    "transfer_path": BASE / runner.AREA / "transfer/protocol.json",
                    "origin_override": "2018-04-30",
                },
            ),
        )
        for origin, terminal, route in cases:
            with self.subTest(origin=origin):
                full_plan = synthetic_plan(origin, terminal)
                plan_for = Mock(return_value=(full_plan, PROTOCOL))
                target = target_for(key=origin + "/0/kelly/pair_24", terminal=terminal)
                self.assertEqual(runner.config_dispatch(BASE, origin), route)
                path, override = route.get("transfer_path"), route.get("origin_override")
                plan, actual = runner.restrict(plan_for, BASE, target, path, override)
                plan_for.assert_called_once_with(path, override)
                self.assertEqual(actual, PROTOCOL)
                self.assertEqual(
                    plan,
                    {
                        **full_plan,
                        "profiles": {"conservative": {"confidence": "99/100"}},
                        "methods": ["kelly"],
                        "ceiling_percent": [20],
                        "regimes": [0],
                        "access": {"pair_24": [2, 4]},
                    },
                )
                self.assertEqual(full_plan, synthetic_plan(origin, terminal))

    def test_foreign_calendar_rejected_before_protocol_read(self):
        plan_for = Mock()
        with self.assertRaisesRegex(ValueError, "другой календарь"):
            runner.restrict(plan_for, BASE, target_for(), None, ORIGIN)
        plan_for.assert_not_called()
        with self.assertRaisesRegex(ValueError, "Календарь вне очереди"):
            runner.config_dispatch(BASE, "2022-01-03")

    def test_method_and_mask_outside_plan_rejected(self):
        plan_for = Mock(return_value=(synthetic_plan(), PROTOCOL))
        for key in (ORIGIN + "/0/unknown/pair_24", ORIGIN + "/0/kelly/pair_99"):
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError, "за пределами исходного плана"):
                    runner.restrict(plan_for, BASE, target_for(key=key), None, None)

    def test_foreign_ledger_method_rejected_before_engine(self):
        baseline = synthetic_tape()
        ledger = Mock(side_effect=AssertionError("Достигнут торговый вызов"))
        core = SimpleNamespace(
            native_inputs=Mock(),
            price_model=SimpleNamespace(
                ACCESS=("normal",), replace_market=Mock(return_value=({"normal": baseline},))
            ),
            GATE=SimpleNamespace(ledger_case=ledger),
            paired=SimpleNamespace(pack=Mock()),
            study_spec=Mock(return_value=(synthetic_plan(), PROTOCOL)),
        )

        def fake_run(mode, out, **route):
            self.assertEqual(mode, 0)
            self.assertEqual(route, {})
            plan, actual = core.study_spec(None, None)
            self.assertEqual(plan["methods"], ["kelly"])
            self.assertEqual(actual, PROTOCOL)
            core.price_model.replace_market(baseline)
            core.GATE.ledger_case("markowitz", baseline)

        core.run = fake_run
        state = {"engine_calls": 0, "adapter_commit": ADAPTER}
        with TemporaryDirectory() as output:
            with self.assertRaisesRegex(ValueError, "другой метод"):
                runner.run_target(core, BASE, target_for(), Path(output), state)
            self.assertFalse((Path(output) / "call.json").exists())
        self.assertEqual(state["engine_calls"], 0)
        ledger.assert_not_called()

    def test_exact_mask_rejects_same_size_wrong_security(self):
        baseline = synthetic_tape()
        march, may = map(date.fromisoformat, ("2021-03-01", "2021-05-03"))
        correct = {(march, "common"), (may, "common")}
        wrong = {(march, "other"), (may, "common")}
        core = SimpleNamespace(digest=digest)
        selected = (*baseline[:7], baseline[7] - correct)
        self.assertEqual(
            runner.bind_mask(core, target_for(), baseline, baseline, selected),
            digest([("2021-03-01", "common"), ("2021-05-03", "common")]),
        )
        other = (*baseline[:7], baseline[7] - wrong)
        with self.assertRaisesRegex(ValueError, "другой маски"):
            runner.bind_mask(core, target_for(), baseline, baseline, other)


def synthetic_trace():
    return {
        "stop": None,
        "daily_common": [{} for _ in range(252)] + [
            {
                "date": TERMINAL,
                "nav_usd": "99500",
                "settled_cash_usd": "88500",
                "unsettled_sales_usd": "100",
                "marked_positions_usd": "10000",
                "dividend_receivables_usd": "900",
                "receivable_count": 1,
            }
        ],
        "decisions": {str(i): {} for i in range(12)},
        "accounting_full_own_trace": {
            "fees_usd": "3",
            "traded_notional_usd": "10000",
            "ending_receivables_usd": "900",
            "ending_unsettled_sales_usd": "100",
            "released_dividend_claims": 2,
            "gross_distributions_usd": "40",
        },
        "orders_common": [],
        "fills_common": [],
    }


def saved_result(attempt, target, trace):
    metrics = runner.terminal_metrics(trace, target.book)
    record = {
        **target.binding,
        "adapter_commit": ADAPTER,
        "status": "PASS",
        "step": "complete",
        "engine_calls": 1,
        "trace_sha256": target.trace_sha,
        "mask_sha256": digest(["synthetic"]),
        "metrics": metrics,
    }
    (attempt / "trace.json").write_bytes(runner.trace_bytes(trace))
    runner.save(
        attempt / "call.json",
        {**target.binding, "adapter_commit": ADAPTER, "mask_sha256": record["mask_sha256"]},
    )
    runner.save(
        attempt / "witness.json",
        {**target.binding, "adapter_commit": ADAPTER, "trace_sha256": target.trace_sha},
    )
    runner.save(attempt / "native-report.json", {"synthetic": True})
    for stem in ("witness", "native-report"):
        record[stem.replace("-", "_") + "_sha256"] = runner.digest_file(
            attempt / (stem + ".json")
        )
    runner.save(attempt / "result.json", record)
    return record


class ResumeTest(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory())
        self.root = Path(self.directory)
        self.trace = synthetic_trace()
        self.target = target_for(trace_sha=digest(self.trace))

    def test_interrupted_attempt_preserved_and_complete_attempt_resumes(self):
        first, record = runner.prepare_attempt(self.root, self.target, ADAPTER, False)
        self.assertIsNone(record)
        partial = first / "result.json.partial"
        partial.write_bytes(b'{"step":')
        second, record = runner.prepare_attempt(self.root, self.target, ADAPTER, False)
        self.assertIsNone(record)
        self.assertNotEqual(first, second)
        self.assertEqual(second.name, "attempt-002")
        self.assertEqual(partial.read_bytes(), b'{"step":')
        accepted = saved_result(second, self.target, self.trace)
        self.assertEqual(accepted["metrics"]["loss_after_writeoff_usd"], "3480")

        args = SimpleNamespace(
            through=1, retry=1, out=self.root, adapter_commit=ADAPTER, base=BASE
        )
        with patch.object(runner, "run_target") as calculate:
            runner.run(args, None, [self.target])
            calculate.assert_not_called()
        self.assertEqual(sorted(p.name for p in second.parent.iterdir()), ["attempt-001", "attempt-002"])

    def test_metrics_mutation_rejected_while_status_still_pass(self):
        attempt, _ = runner.prepare_attempt(self.root, self.target, ADAPTER, False)
        record = saved_result(attempt, self.target, self.trace)
        self.assertEqual(runner.validate_attempt(attempt, self.target, ADAPTER), record)
        changed = deepcopy(record)
        changed["metrics"]["loss_after_writeoff_usd"] = "3481"
        self.assertEqual(changed["status"], "PASS")
        (attempt / "result.json").unlink()
        runner.save(attempt / "result.json", changed)
        with self.assertRaisesRegex(ValueError, "Неполная привязка выписки"):
            runner.prepare_attempt(self.root, self.target, ADAPTER, False)

    def test_same_trace_hash_cannot_replace_different_key(self):
        attempt, _ = runner.prepare_attempt(self.root, self.target, ADAPTER, False)
        saved_result(attempt, self.target, self.trace)
        other = replace(self.target, ordinal=2, key=ORIGIN + "/0/markowitz/pair_24")
        self.assertEqual(other.trace_sha, self.target.trace_sha)
        with self.assertRaisesRegex(ValueError, "Подмена ключа"):
            runner.validate_attempt(attempt, other, ADAPTER)


if __name__ == "__main__":
    unittest.main()
