"""Повтор публичной сводки R167"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование: run.py ROOT OUT DATA")
    sources = Path(sys.argv[1]).resolve() / "research" / "hq_reviews"
else:
    sources = HERE.parents[2]
sys.path.insert(0, str(sources))
sys.path.insert(0, str(HERE))

from r167 import feed

from api import settlement


def main(out, data):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    stage = "panel"
    try:
        rows = feed.panel(Path(data))
        feed.require(len(rows) == 270, "STOP_SCOPE")
        stage = "settlement"
        result = settlement(rows)
        feed.require(
            all(all(value is not None for value in group["first_grid"].values())
                for group in result.values()),
            "STOP_FULL_CREDIT",
        )
    except (OSError, ValueError, KeyError, ArithmeticError, StopIteration) as error:
        # Сообщения нижележащих модулей могут содержать частные реквизиты
        message = str(error)
        reason = message if message in {
            "STOP_SCOPE", "STOP_THRESHOLD_GRID", "STOP_FULL_CREDIT"
        } else type(error).__name__
        result = dict(status="STOP", stage=stage, reason=reason)
        exit_code = 2
    else:
        exit_code = 0

    (out / "summary.json").write_text(
        json.dumps({"result": result}, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return exit_code


if __name__ == "__main__":
    sys.exit(main(*sys.argv[2:]))
