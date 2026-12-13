"""Проверка архивной проводки J2 на искусственных входах со штатным риском."""

import io
import json
import sys
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import asdict, replace
from decimal import localcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from .. import run as a2
from .. import selection as a2_selection
from ..h2 import run as h2
from ..test_joint import artificial_archive
from . import handoff, review, run, selection
from .traversal import COUNTER_VERSION


def archive_fixture():
    archive = artificial_archive()
    annual = a2.p19.ANNUAL
    settings, config, rule, seeds = annual.STRESS.annual.execution_settings(
        annual.paired.load_json(annual.STRESS.PROTOCOL)
    )
    rng = np.random.default_rng(10371)
    windows = {}
    for day, (names, _) in archive.windows.items():
        returns = rng.normal(0.0007, 0.003, (rule["historical_sessions"], len(names)))
        closes = np.exp(np.cumsum(returns, axis=0))
        windows[day] = (names, closes * (100 / closes[-1]))
    return replace(
        archive,
        settings={**settings, **archive.settings},
        config=config,
        rule=rule,
        profile=config["profiles"]["conservative"],
        grid=tuple(seeds["grid"]),
        windows=windows,
    )


def missing_first_price():
    archive = archive_fixture()
    archive.tape[2][a2.FIRST].loc[0, "close_nominal_candidate_usd"] = np.nan
    return archive


@contextmanager
def observe_calls():
    labels = {
        a2.Archive.standard.__code__: "standard",
        a2.Archive.admit.__code__: "admit",
        a2.p19.ANNUAL.year.retry_certified_design.__code__: "design",
        a2.p19.verify_draws.__code__: "seeds",
        a2.p19.cash_prefix.DEVELOPMENT.active_independent_assess.__code__: "independent_M05",
        a2_selection.select.__code__: "old_selection",
        selection.select.__code__: "J2",
        run.synthetic_dependencies.__wrapped__.__code__: "synthetic_dependencies",
    }
    calls = []

    def profile(frame, event, _):
        if event != "call":
            return
        label = labels.get(frame.f_code)
        if label == "standard":
            label = "P23_first" if frame.f_locals["first"] else "native_second"
        if label is not None:
            calls.append(label)

    previous = sys.getprofile()
    sys.setprofile(profile)
    try:
        yield calls
    finally:
        sys.setprofile(previous)


class ArchiveWiring(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.scratch = Path(directory.name)

    def test_archive_fixture_genuine_risk_and_offline_repeat(self):
        frozen = self.scratch / "frozen"
        with observe_calls() as calls:
            result = run.execute_archive_fixture(frozen, prepare=archive_fixture)
        self.assertEqual(result["status"], handoff.AWAITING_REVIEW)
        self.assertEqual(result["source"], handoff.ARCHIVE_TEST)
        self.assertEqual(result["requested_tape"], ["2021-06-30", "2021-07-30"])
        self.assertEqual(result["received_tape"], result["requested_tape"])
        self.assertEqual(calls.count("P23_first"), 1)
        self.assertEqual(calls.count("native_second"), 1)
        self.assertEqual(calls.count("J2"), 1)
        self.assertLess(calls.index("P23_first"), calls.index("native_second"))
        self.assertLess(calls.index("native_second"), calls.index("J2"))
        self.assertLess(calls.index("J2"), calls.index("admit"))
        self.assertEqual(calls.count("design"), 2)
        self.assertEqual(calls.count("seeds"), 2)
        self.assertGreaterEqual(calls.count("independent_M05"), 3)
        self.assertNotIn("old_selection", calls)
        self.assertNotIn("synthetic_dependencies", calls)

        for day in result["requested_tape"]:
            row = result["scenarios"][day]
            self.assertEqual(
                (row["design_count"], row["independent_count"], row["overlap"]),
                (768, 4096, 0),
            )
            self.assertEqual(row["design_seed"], a2.SEEDS[day]["design"])
            self.assertEqual(
                row["independent_first_seed"], a2.SEEDS[day]["independent_start"]
            )
        second = result["second"]["selection"]
        self.assertEqual(second["counter_version"], COUNTER_VERSION)
        self.assertTrue(second["complete"])
        self.assertGreater(second["enumerated_vectors"], 0)
        self.assertEqual(
            result["handoff"]["canonical_rows"], second["enumerated_vectors"]
        )

        archive = archive_fixture().through(a2.FIRST)
        with (
            run.archive_dependencies(),
            localcontext() as money,
            threadpool_limits(limits=1),
        ):
            money.prec = 40
            first = archive.snapshot(
                a2.FIRST,
                {
                    "positions": {},
                    "nav_usd": a2.INITIAL,
                    "settled_cash_usd": a2.INITIAL,
                },
            )
            _, batch = archive.standard(first, first=True)
        self.assertEqual(batch.audit["status"], a2.PASSED)
        self.assertEqual(
            (frozen / "first-decision.json").read_bytes(),
            handoff.payload({"signal": asdict(first), "package": asdict(batch)}),
        )

        with patch.object(
            a2, "archive_feed", side_effect=AssertionError("Открылся хранитель")
        ) as keeper:
            proof = review.reproduce(frozen, source=handoff.ARCHIVE_TEST)
            proof_path, _ = handoff.write_receipt(self.scratch, "external", proof)
            h2_out = self.scratch / "h2"
            h2_out.mkdir()
            auxiliary = h2.calculate(
                frozen,
                proof_path,
                proof["binding"]["attempt_id"],
                h2.code_identity(),
                h2_out,
                source=handoff.ARCHIVE_TEST,
            )
            self.assertEqual(auxiliary["status"], "complete")
            self.assertEqual(auxiliary["parity"]["status"], "matched")
            self.assertEqual(auxiliary["canonical_sha256"], second["canonical_sha256"])
            keeper.assert_not_called()
        print(
            json.dumps(
                {
                    "source": result["source"],
                    "requested": result["requested_tape"],
                    "received": result["received_tape"],
                    "calls": calls,
                    "work": second["work"],
                    "vectors_before_cash": second["enumerated_vectors"],
                    "journal_sha256": second["canonical_sha256"],
                    "offline_keeper_calls": keeper.call_count,
                    "h2_parity": auxiliary["parity"]["status"],
                },
                sort_keys=True,
            )
        )

    def test_early_failure_never_requests_second(self):
        out = self.scratch / "early"
        with self.assertRaisesRegex(ValueError, "Нет сигнальной цены"):
            run.execute_archive_fixture(out, prepare=missing_first_price)
        error = handoff.read_json(out / "error.json")
        self.assertEqual(error["requested_tape"], ["2021-06-30"])
        self.assertEqual(error["received_tape"], ["2021-06-30"])
        self.assertFalse((out / "second-decision.json").exists())
        print(json.dumps({"early_failure_requests": error["requested_tape"]}))

    def test_late_request_is_rejected_before_forwarding(self):
        out = self.scratch / "late"

        def request_late(read, *_args, **_kwargs):
            read(a2.TERMINAL)

        with (
            patch.object(a2, "run_stages", request_late),
            self.assertRaisesRegex(ValueError, "Недоступная граница выдачи"),
        ):
            run.execute_archive_fixture(out, prepare=archive_fixture)
        error = handoff.read_json(out / "error.json")
        self.assertEqual(error["requested_tape"], [])
        self.assertEqual(error["received_tape"], [])
        with self.assertRaisesRegex(ValueError, "данные вне среза"):
            run.check_prefix(archive_fixture(), a2.SECOND)
        print(json.dumps({"forwarded_for_late_request": error["requested_tape"]}))

    def test_archival_parser_has_only_first_phase(self):
        out = self.scratch / "cli"
        base = ["j2.run", "--archive-freeze", "--out", str(out)]
        with patch.object(
            run, "execute_archive", return_value={"status": handoff.AWAITING_REVIEW}
        ) as execute:
            with patch.object(sys, "argv", base), redirect_stdout(io.StringIO()):
                run.main()
            execute.assert_called_once_with(out)
            with (
                patch.object(
                    sys,
                    "argv",
                    [*base, "--resume", "old", "--review-receipt", "old.json"],
                ),
                redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as caught,
            ):
                run.main()
            self.assertEqual(caught.exception.code, 2)
            execute.assert_called_once_with(out)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
