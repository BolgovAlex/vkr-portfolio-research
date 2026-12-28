"""Run the complete local unittest suite and save actual, reproducible results."""
from __future__ import annotations

import hashlib
import io
import json
from datetime import datetime, timezone
from pathlib import Path
import platform
import sys
import unittest


ROOT = Path(__file__).resolve().parent
FROZEN_ORACLE_SHA256 = "6ecd243daef7c4822cf09a74deed881e88176fe20d69219fdb925e5aad700d40"


class RecordedResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.case_results = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.case_results.append({"test": test.id(), "status": "passed"})

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.case_results.append({"test": test.id(), "status": "failed"})

    def addError(self, test, err):
        super().addError(test, err)
        self.case_results.append({"test": test.id(), "status": "error"})

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.case_results.append({"test": test.id(), "status": "skipped", "reason": reason})


def main() -> int:
    sys.path.insert(0, str(ROOT))
    oracle_path = ROOT / "fixtures" / "control_cases.json"
    oracle_hash = hashlib.sha256(oracle_path.read_bytes()).hexdigest()
    if oracle_hash != FROZEN_ORACLE_SHA256:
        raise RuntimeError("Frozen independent expected values changed; review them before running the checks")
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream, verbosity=2, resultclass=RecordedResult).run(suite)
    report_dir = ROOT / "reports"
    report_dir.mkdir(exist_ok=True)
    logs = f"Python {platform.python_version()}\nOracle SHA256: {oracle_hash}\n\n" + stream.getvalue()
    (report_dir / "test_results.txt").write_text(logs, encoding="utf-8")
    report = {
        "executed_at_utc": datetime.now(timezone.utc).isoformat(),
        "python_version": platform.python_version(),
        "stdlib_unittest": True,
        "external_dependencies": [],
        "oracle_sha256": oracle_hash,
        "tested_source_sha256": {
            name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            for name in (
                "corporate_events.py", "tests/test_control_cases.py",
                "tests/test_guards.py", "tests/test_audit_regressions.py", "run_checks.py",
            )
        },
        "expected_values_source": "Eight original hand-calculated cases remain frozen; separate adversarial audit regressions test economic invariants and holder rights",
        "tests_run": result.testsRun,
        "failures": len(result.failures), "errors": len(result.errors), "skipped": len(result.skipped),
        "all_passed": result.wasSuccessful() and result.testsRun > 0 and not result.skipped,
        "cases": result.case_results,
        "historical_strategy_tested": False,
        "full_pilot_ready_for_backtest": False,
    }
    (report_dir / "test_results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(logs, end="")
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
