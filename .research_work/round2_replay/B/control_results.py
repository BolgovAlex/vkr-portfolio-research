"""Record actual snapshots while running the eight existing synthetic controls.

This is an execution logger, not an independent oracle. Expected numbers remain
the pre-existing constants in fixtures/control_cases.json. Incomplete diagnostic
valuations are explicitly requested; they are never submitted as strategy NAV.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
import hashlib
import io
import json
from pathlib import Path
import platform
import unittest

from tests.test_control_cases import CASES, CorporateEventControlCases


ROOT = Path(__file__).resolve().parent
FROZEN_ORACLE_SHA256 = "6ecd243daef7c4822cf09a74deed881e88176fe20d69219fdb925e5aad700d40"


def serializable(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    raise TypeError(type(value).__name__)


class RecordingControls(CorporateEventControlCases):
    def setUp(self):
        super().setUp()
        self.actual_snapshots = []

    def _assert_nav(self, ledger, total, known=None):
        state = ledger.state
        value = ledger.valuation(allow_incomplete=True)
        entries = ledger.journal
        snapshot = {
            "checkpoint": len(self.actual_snapshots) + 1,
            "last_moment": asdict(state.last_moment) if state.last_moment is not None else None,
            "last_event_id": entries[-1].event_id if entries else None,
            "last_action_stage": entries[-1].stage if entries else None,
            "expected_nav_argument_from_original_test": total,
            "expected_known_subtotal_argument_from_original_test": known,
            "actual_valuation": asdict(value),
            "actual_cash": state.cash,
            "actual_positions": dict(state.positions),
            "actual_sellable": dict(state.sellable),
            "actual_unit_scales": dict(state.unit_scales),
            "actual_marks": {key: asdict(mark) for key, mark in state.marks.items()},
            "actual_claims": {key: asdict(claim) for key, claim in state.receivables.items()},
            "successful_journal_entry_count": len(entries),
            "nav_assertion_passed": False,
        }
        self.actual_snapshots.append(snapshot)
        # The original test assertions remain authoritative for pass/fail.
        super()._assert_nav(ledger, total, known)
        snapshot["nav_assertion_passed"] = True


class RecordingResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.case_results = []

    def _record(self, test, status, detail=None):
        number = int(test._testMethodName.split("_")[1])
        case_id = next(key for key in CASES if key.startswith(f"C{number:02}_"))
        record = {
            "case_id": case_id, "test": test.id(), "status": status,
            "snapshots": getattr(test, "actual_snapshots", []),
        }
        if detail is not None:
            record["detail"] = detail
        self.case_results.append(record)

    def addSuccess(self, test):
        super().addSuccess(test)
        self._record(test, "passed")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._record(test, "failed", self._exc_info_to_string(err, test))

    def addError(self, test, err):
        super().addError(test, err)
        self._record(test, "error", self._exc_info_to_string(err, test))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self._record(test, "skipped", reason)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "control_actuals.json")
    args = parser.parse_args()
    fixture_hash = hashlib.sha256((ROOT / "fixtures" / "control_cases.json").read_bytes()).hexdigest()
    if fixture_hash != FROZEN_ORACLE_SHA256:
        raise RuntimeError("Original frozen oracle changed; actual logging stopped")
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RecordingControls)
    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream, verbosity=2, resultclass=RecordingResult).run(suite)
    report = {
        "executed_at_utc": datetime.now(timezone.utc).isoformat(),
        "python_version": platform.python_version(),
        "data_kind": "synthetic",
        "purpose": "Actual execution logging of the existing eight controls, not a new oracle",
        "expected_values_source": "Unchanged frozen fixtures/control_cases.json and original test arguments",
        "oracle_sha256": fixture_hash,
        "executed_source_sha256": {
            name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            for name in ("corporate_events.py", "tests/test_control_cases.py", "control_results.py")
        },
        "tests_run": result.testsRun,
        "failures": len(result.failures), "errors": len(result.errors), "skipped": len(result.skipped),
        "all_passed": result.wasSuccessful() and result.testsRun == 8 and not result.skipped,
        "cases": result.case_results,
        "test_log": stream.getvalue(),
        "historical_strategy_executed": False,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=serializable) + "\n", encoding="utf-8")
    print(stream.getvalue(), end="")
    print(f"Wrote {args.output}")
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
