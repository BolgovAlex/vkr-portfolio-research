"""Run the actual unittest suite and save a machine-readable result and log."""

import io
import json
from pathlib import Path
import platform
import sys
from time import perf_counter
import unittest


def main() -> None:
    root = Path(__file__).resolve().parent
    output = root / "results"
    output.mkdir(exist_ok=True)
    suite = unittest.defaultTestLoader.discover(str(root / "tests"), top_level_dir=str(root))
    log = io.StringIO()
    begin = perf_counter()
    result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
    seconds = perf_counter() - begin
    (output / "test_results.txt").write_text(log.getvalue(), encoding="utf-8")
    summary = {
        "tests_run": result.testsRun, "failures": len(result.failures),
        "errors": len(result.errors), "skipped": len(result.skipped),
        "expected_failures": len(result.expectedFailures),
        "unexpected_successes": len(result.unexpectedSuccesses),
        "successful": result.wasSuccessful(), "seconds": seconds,
        "python": sys.version, "platform": platform.platform(),
        "scope": "synthetic accounting, causal access, completed labels, joint generation, Monte Carlo inference",
    }
    (output / "test_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(log.getvalue(), end="")
    print(json.dumps(summary, indent=2))
    raise SystemExit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
