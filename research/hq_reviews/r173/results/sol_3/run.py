"""Повтор публичной сводки R173 Sol 3"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
KNOWN_STOPS = {
    "STOP_SCOPE": "SCOPE",
    "STOP_BALANCE": "BALANCE",
    "STOP_MULTIPLIER": "MULTIPLIER",
    "STOP_CHOICE": "CHOICE",
    "STOP_HIT_BALANCE": "HIT_BALANCE",
}
MISSING = {"UNKNOWN_MISSING_OUTCOME", "UNKNOWN - изменение позиции"}


def _calculate(root, data):
    sys.path.insert(0, str(Path(root).resolve() / "research" / "hq_reviews"))
    sys.path.insert(0, str(HERE))
    from r173 import feed

    from api import tail

    rows = feed.panel(Path(data))
    result = tail(rows)
    feed.require(
        (result["months"], result["active"]) == (270, 205)
        and 0 < result["evaluated"] <= 181,
        "STOP_SCOPE",
    )
    return result


def _status(reason, status="STOP"):
    return {"result": {"status": status, "reason": reason}}


def _failure(error):
    code = error.args[0] if isinstance(error, ValueError) and error.args else None
    if type(code) is str and code in MISSING:
        return _status("MISSING_OUTCOME", "UNKNOWN")
    reason = KNOWN_STOPS.get(code, "INPUT_OR_CONTRACT") if type(code) is str else "INPUT_OR_CONTRACT"
    return _status(reason)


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
        print(json.dumps(_status("OUTPUT_DIRECTORY")), file=sys.stderr)
        return 2

    try:
        payload = {"result": _calculate(root, data)}
        exit_code = 0
    except Exception as error:
        payload = _failure(error)
        exit_code = 2

    try:
        _write(out, payload)
    except Exception:
        print(json.dumps(_status("OUTPUT_WRITE")), file=sys.stderr)
        return 2
    return exit_code


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print(json.dumps(_status("ARGUMENTS")), file=sys.stderr)
        sys.exit(2)
    sys.exit(main(*sys.argv[1:]))
