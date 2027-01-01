"""Учебный портфель, продолжение и расчет восстановления лимитов"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research" / "hq_reviews"))

if __name__ == "__main__":
    if sys.argv[1:2] == ["repair"]:
        from r195.acceptance.app import main

        main(sys.argv[2:])
    else:
        if sys.argv[1:2] in (["--help"], ["-h"]):
            print(
                "  repair --book ФАЙЛ   рассчитать возврат в лимиты без записи в счет\n"
            )
        from r185.acceptance.app import main

        main()
