"""Запись только сводных счетчиков и знаков в новый внешний каталог"""

import json
from pathlib import Path
import sys


def main():
    if len(sys.argv) != 3:
        raise ValueError
    root, out = (Path(s).resolve() for s in sys.argv[1:])
    here = Path(__file__).resolve()
    if root != here.parents[5] or out.is_relative_to(root) or out.exists():
        raise ValueError
    sys.path.insert(0, str(here.parents[3]))
    from r219.results.astra.api import study

    payload = json.dumps({"result": study()}, ensure_ascii=False, indent=2, allow_nan=False)
    out.mkdir(parents=True, exist_ok=False)
    (out / "summary.json").write_text(payload + "\n", encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except FileNotFoundError:
        raise SystemExit("UNKNOWN") from None
    except ValueError as exc:
        raise SystemExit("UNKNOWN" if str(exc).startswith("UNKNOWN") else "STOP") from None
    except Exception:
        raise SystemExit("STOP") from None
