"""Воспроизвести отчет о лимитах на вымышленном счете R185"""

import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[3]))


def main(argv):
    if len(argv) != 2:
        print("STOP - нужны корень копии и новый внешний каталог", file=sys.stderr)
        return 2
    try:
        root, out = (Path(arg).resolve() for arg in argv)
        if root != HERE.parents[5] or out.is_relative_to(root) or out.exists():
            raise ValueError("STOP каталоги")

        from r185.results.sol_1.api import study

        result = json.dumps(
            {"result": study()}, ensure_ascii=False, indent=2, allow_nan=False
        )
    except FileNotFoundError:
        print("UNKNOWN - отсутствует вход", file=sys.stderr)
        return 1
    except ValueError as error:
        status = "UNKNOWN" if str(error).startswith("UNKNOWN") else "STOP"
        print(f"{status} - вход или параметры не прошли проверку", file=sys.stderr)
        return 1
    except Exception:
        print("STOP - расчет не завершен", file=sys.stderr)
        return 1
    try:
        out.mkdir(parents=True, exist_ok=False)
        with (out / "summary.json").open("x", encoding="utf-8") as target:
            target.write(result + "\n")
    except OSError:
        print("STOP - не удалось записать результат", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
