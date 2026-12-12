"""Независимый контроль барьера выдачи ленты A2 на искусственных входах."""

import io
import json
import sys
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution import (
    handoff,
    review,
    run,
)
from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.test_joint import (
    artificial_archive,
)


def fixed_design(window, _rule, config, seed, _retries):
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


def fixed_draws(seed, independent, _context, config):
    return {
        "design_seed": seed,
        "independent_start": independent,
        "design_paths": config["selection_paths"],
        "independent_paths": config["evaluation_paths"],
    }


def fixed_risk(names, _history, _law, covariance, states, profile, config, _seed):
    return run.GATE.assess(
        np.zeros((config["evaluation_paths"], 2, len(names))),
        names,
        covariance,
        states,
        profile,
    )


class IndependentGateCheck(unittest.TestCase):
    def setUp(self):
        isolated = TemporaryDirectory(prefix="p37-a2-review-")
        self.addCleanup(isolated.cleanup)
        self.scratch = Path(isolated.name)
        self.next_run = 0
        self.frozen, self.reviewed = self.verified_attempt()

    def path(self, label):
        self.next_run += 1
        return self.scratch / f"{self.next_run}-{label}"

    @contextmanager
    def artificial_dependencies(self):
        # Математика отбора, приемка и квитанции проходят штатные функции
        with (
            patch.object(run, "check_inputs"),
            patch.object(review, "check_inputs"),
            patch.object(run.p19.ANNUAL.year, "retry_certified_design", fixed_design),
            patch.object(run.p19, "verify_draws", fixed_draws),
            patch.object(
                run.p19.cash_prefix.DEVELOPMENT, "active_independent_assess", fixed_risk
            ),
        ):
            yield

    def execute(self, *, frozen=None, receipt=None, altered=False, before_read=None):
        out = self.path("run")
        requested = []
        argv = ["run", "--run-archive", "--out", str(out)]
        if frozen is not None:
            argv += ["--resume", str(frozen)]
        if receipt is not None:
            argv += ["--review-receipt", str(receipt)]
        source = (
            artificial_archive("events", run.FIRST) if altered else artificial_archive()
        )
        source.windows = {day: (("A", "B"), np.ones((23, 2))) for day in run.EXECUTIONS}
        source.design_seeds = {
            day: run.SEEDS[str(day)]["design"] for day in run.EXECUTIONS
        }

        @contextmanager
        def provider(*_args, **kwargs):
            allowed = kwargs.get("boundaries", (run.FIRST, run.SECOND))

            def read(day):
                requested.append(day)
                if before_read is not None:
                    before_read(day)
                if day not in allowed:
                    raise AssertionError(f"Запрошена дата вне разрешенной фазы {day}")
                return source.through(day)

            yield read

        rejected = None
        with (
            self.artificial_dependencies(),
            patch.object(run, "archive_feed", provider),
            patch.object(sys, "argv", argv),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            try:
                run.main()
            except (ValueError, KeyError, OSError, SystemExit) as exc:
                if isinstance(exc, SystemExit) and exc.code in (0, None):
                    raise
                rejected = exc

        return out, requested, rejected

    def inspect(self, directory, output):
        with (
            self.artificial_dependencies(),
            patch.object(
                run, "archive_feed", side_effect=AssertionError("Ревью запросило ленту")
            ),
            patch.object(
                sys,
                "argv",
                ["review", "--frozen", str(directory), "--out", str(output)],
            ),
            redirect_stdout(io.StringIO()),
        ):
            review.main()

    def verified_attempt(self):
        directory, dates, rejected = self.execute()
        self.assertIsNone(rejected)
        self.assertEqual(dates, [run.FIRST, run.SECOND])
        for name in (
            "attempt.json",
            "result.json",
            "first-decision.json",
            "common-book.json",
            "second-decision.json",
            "second-admission.json",
            "second-inputs.json",
            "second-window.npy",
        ):
            self.assertTrue((directory / name).is_file(), name)
        self.assertEqual(
            json.loads((directory / "result.json").read_bytes())["status"],
            "awaiting_independent_review",
        )
        receipt = self.path("review.json")
        self.inspect(directory, receipt)
        self.assertEqual(json.loads(receipt.read_bytes())["status"], "passed")
        return directory, receipt

    def assert_rejected(self, **args):
        _, dates, rejected = self.execute(**args)
        self.assertIsNotNone(rejected)
        self.assertTrue(all(day <= run.SECOND for day in dates), dates)
        return dates

    def test_external_recount_allows_exactly_one_late_read(self):
        out, dates, rejected = self.execute(frozen=self.frozen, receipt=self.reviewed)
        self.assertIsNone(rejected)
        self.assertEqual(dates, [run.FIRST, run.SECOND, run.TERMINAL])
        self.assertEqual(
            json.loads((out / "result.json").read_bytes())["status"], "complete"
        )
        for name in (
            "first-decision.json",
            "common-book.json",
            "second-decision.json",
            "second-admission.json",
            "second-inputs.json",
            "second-window.npy",
        ):
            self.assertEqual(
                (self.frozen / name).read_bytes(), (out / name).read_bytes(), name
            )

    def test_absent_empty_foreign_and_stale_review_never_read_terminal(self):
        _, foreign = self.verified_attempt()
        empty = self.path("empty.json")
        empty.write_bytes(b"")
        false = self.path("false.json")
        false.write_bytes(b"{}")
        stale = self.path("stale.json")
        old = json.loads(self.reviewed.read_bytes())
        old["binding"]["code"]["commit"] = "0" * 40
        stale.write_text(json.dumps(old))
        cases = {
            "missing_argument": None,
            "missing_file": self.path("absent.json"),
            "empty_file": empty,
            "empty_object": false,
            "foreign_attempt": foreign,
            "old_code": stale,
        }
        for label, receipt in cases.items():
            with self.subTest(case=label):
                self.assert_rejected(frozen=self.frozen, receipt=receipt)

    def test_changed_frozen_files_and_roles_never_read_terminal(self):
        for name in (
            "first-decision.json",
            "common-book.json",
            "second-decision.json",
            "second-admission.json",
            "second-inputs.json",
            "second-window.npy",
        ):
            with self.subTest(file=name):
                changed = self.path("altered")
                copytree(self.frozen, changed)
                target = changed / name
                target.write_bytes(target.read_bytes() + b"\n")
                self.assert_rejected(frozen=changed, receipt=self.reviewed)
        for role in ("J", "M", "S", "F"):
            with self.subTest(role=role):
                changed = self.path("altered")
                copytree(self.frozen, changed)
                target = changed / "second-decision.json"
                decision = json.loads(target.read_bytes())
                decision["orders"][role][0][1] = "99"
                target.write_text(json.dumps(decision))
                self.assert_rejected(frozen=changed, receipt=self.reviewed)

    def test_changed_replay_never_reads_terminal(self):
        self.assertEqual(
            self.assert_rejected(
                frozen=self.frozen, receipt=self.reviewed, altered=True
            ),
            [run.FIRST, run.SECOND],
        )

    def test_mutation_after_precheck_never_reads_terminal(self):
        for name in ("review", "common-book.json"):
            with self.subTest(target=name):
                changed = self.path("race")
                copytree(self.frozen, changed)
                receipt = self.path("race-review.json")
                receipt.write_bytes(self.reviewed.read_bytes())
                path = receipt if name == "review" else changed / name

                def change(day, target=path):
                    if day == run.SECOND:
                        target.write_bytes(b"{}")

                self.assertEqual(
                    self.assert_rejected(
                        frozen=changed, receipt=receipt, before_read=change
                    ),
                    [run.FIRST, run.SECOND],
                )

    def test_offline_review_recalculates_a_resealed_edited_decision(self):
        changed = self.path("resealed")
        copytree(self.frozen, changed)
        submission_path = changed / "second-decision.json"
        submission = json.loads(submission_path.read_bytes())
        submission["selection"]["reason"] = "Artificially changed projection"
        submission_path.write_bytes(handoff.payload(submission))
        admission_path = changed / "second-admission.json"
        admission = json.loads(admission_path.read_bytes())
        admission["decision_sha256"] = handoff.digest(submission)
        admission_path.write_bytes(handoff.payload(admission))
        result_path = changed / "result.json"
        result = json.loads(result_path.read_bytes())
        identity = handoff.code_identity()
        result["handoff"] = handoff.binding(changed, identity)
        result_path.write_bytes(handoff.payload(result))
        self.assertEqual(handoff.sealed(changed, identity), result["handoff"])
        receipt = self.path("review.json")
        with self.assertRaisesRegex(ValueError, "повтор разошелся во второй заявке"):
            self.inspect(changed, receipt)
        self.assertFalse(receipt.exists())


if __name__ == "__main__":
    unittest.main()
