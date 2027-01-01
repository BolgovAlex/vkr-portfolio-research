"""Автономная демонстрация перевода на вымышленных условиях TEST"""

import argparse
from fractions import Fraction
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import CENTS, LIMIT, risk, transfer


def display(value, places):
    return f"{value:,.{places}f}".replace(",", " ").replace(".", ",")


def demo():
    q_ind = Fraction(7, 32)
    q_max = Fraction(3, 8)
    zi, zr = Fraction(1), LIMIT / q_max
    capital = display(Fraction(CENTS, 100), 2)
    lines = [
        f"TEST - вымышленный счет {capital} USD",
        "Брокерское подключение отсутствует",
        f"Лимит VaR95 всего капитала - 25% или {display(LIMIT * CENTS / 100, 2)} USD",
    ]
    for label, z, up in (("i", zi, False), ("r", zr, False), ("r вверх на 1 цент", zr, True)):
        amount, reserve = transfer(z, round_up=up)
        lines.extend((
            "",
            f"{label} | перевод {display(Fraction(amount, 100), 2)} USD | "
            f"остаток {display(Fraction(reserve, 100), 2)} USD",
        ))
        for name, q in (("Независимость", q_ind), ("Худшая связь полугодий", q_max)):
            share, dollars = risk(amount, q)
            verdict = "ЛИМИТ СОБЛЮДЕН" if share <= LIMIT else "ПРЕВЫШЕНИЕ ЛИМИТА"
            lines.append(
                f"  {name} - {display(100 * share, 8)}% "
                f"или {display(dollars, 5)} USD | {verdict}"
            )
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", required=True, help="показать пример TEST")
    parser.parse_args()
    print(demo())


if __name__ == "__main__":
    main()
