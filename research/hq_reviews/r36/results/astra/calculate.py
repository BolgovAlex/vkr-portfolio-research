"""Численная проверка в отдельном процессе на копии входа одной книги"""
import json
from pathlib import Path
import sys


def restrict(folder):
    library = Path(sys.base_prefix).resolve() / "lib"

    def audit(event, args):
        if event == "open" and isinstance(args[0], (bytes, str)):
            path = Path(args[0]).resolve()
            if path.name == "targets.csv" or not (path.is_relative_to(folder) or path.is_relative_to(library)):
                raise PermissionError("outside calculation")
        if event in ("subprocess.Popen", "os.exec", "os.system"):
            raise PermissionError("no launch")

    sys.addaudithook(audit)


def calculate(model, seal):
    import check_math
    import derive

    key = model, "2020-01-31"
    checked = []
    if model == "M":
        check_math.markowitz(key, seal, checked)
    else:
        check_math.kelly(key, checked)
    check_math.check(checked == ["separate/exact", "separate/binary64", "once/exact", "once/binary64"],
                     "four representations required")
    n, raw = derive.markowitz(seal) if model == "M" else derive.kelly()
    check_math.check(n > 0 and raw, "empty quantities")
    return raw


if __name__ == "__main__":
    folder = Path.cwd().resolve()
    restrict(folder)
    sys.path.insert(0, str(folder))
    try:
        raw = calculate(*sys.argv[1:])
    except (ValueError, KeyError, TypeError, ArithmeticError, IndexError, AttributeError, OSError) as exc:
        issue = getattr(exc, "body", getattr(exc, "issue", {}))
        default = "UNKNOWN" if isinstance(exc, (KeyError, FileNotFoundError)) else "STOP"
        status = issue.get("status", getattr(exc, "status", default))
        reason = issue.get("reason", str(exc) if not isinstance(exc, OSError) else "file access")
        print(json.dumps({"status":status, "reason":reason}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
    sys.stdout.buffer.write(raw)
