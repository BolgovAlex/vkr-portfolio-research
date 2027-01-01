"""Повтор публичной сводки R172 Sol 3 с обезличенным отказом"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _calculate(root, data):
    sys.path.insert(0, str(Path(root).resolve() / "research" / "hq_reviews"))
    sys.path.insert(0, str(HERE))
    from r172 import feed

    from api import risk

    rows = feed.panel(Path(data))
    result = risk(rows)
    feed.require(
        all((group["months"], group["active"]) == (270, 205) for group in result.values()),
        "STOP_SCOPE",
    )
    return result


def _stop(reason):
    return {"result": {"status": "STOP", "reason": reason}}


def _write(out, payload):
    staged = out / ".summary.tmp"
    try:
        staged.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        staged.replace(out / "summary.json")
    finally:
        staged.unlink(missing_ok=True)


def main(root, out, data):
    try:
        out = Path(out)
        out.mkdir(parents=True, exist_ok=False)
    except Exception:
        print(json.dumps(_stop("OUTPUT_DIRECTORY")), file=sys.stderr)
        return 2

    try:
        payload = {"result": _calculate(root, data)}
        exit_code = 0
    except Exception:
        payload = _stop("INPUT_OR_CONTRACT")
        exit_code = 2

    try:
        _write(out, payload)
    except Exception:
        print(json.dumps(_stop("OUTPUT_WRITE")), file=sys.stderr)
        return 2
    return exit_code


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print(json.dumps(_stop("ARGUMENTS")), file=sys.stderr)
        sys.exit(2)
    sys.exit(main(*sys.argv[1:]))
