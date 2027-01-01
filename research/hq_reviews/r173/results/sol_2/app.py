"""Учебный выбор между двумя готовыми составами"""

import argparse
from fractions import Fraction as Q
from math import isfinite, log1p


EPS = 1e-10
FEE = Q(1, 2000)  # 10 б.п. на половину капитала


def choose(score):
    if not isfinite(score):
        raise ValueError("Прогноз")
    return "B" if score > EPS else "H"


def exercise(cal_h, cal_hb):
    choices = {"CAL_H": choose(cal_h), "CAL_HB": choose(cal_hb), "H": "H"}
    directions = {key: int(choices["CAL_HB"] == "B") - int(choices[key] == "B")
                  for key in ("CAL_H", "H")}

    # Готовые вымышленные оценки закрытия открываются после выбора
    left, right = Q("1.05") - FEE, Q("1.02") - FEE
    gross = log1p(float((left - right) / (right + FEE)))
    net = log1p(float((left - right) / right))
    return choices, {key: (direction * gross, direction * net)
                     for key, direction in directions.items()}


def demo(cal_h, cal_hb):
    choices, effects = exercise(cal_h, cal_hb)
    print(f"Прогнозы разности B и H  CAL_H={cal_h:.12g}  CAL_HB={cal_hb:.12g}")
    print(f"Выбор до закрытия  CAL_H={choices['CAL_H']}  CAL_HB={choices['CAL_HB']}  H=H")
    print("Вымышленные множители до комиссии 1,05 для B и 1,02 для H")
    print(f"{'Ориентир':<10}{'До комиссии, лог. б.п.':>24}{'После комиссии, лог. б.п.':>27}")
    for key, (gross, net) in effects.items():
        print(f"{key:<10}{gross * 10000:>24.6f}{net * 10000:>27.6f}")


class DemoParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("Аргументы")


def main(argv=None):
    parser = DemoParser(prog="app.py", description="Выбор состава на вымышленном счете R173")
    parser.add_argument("--cal-h", type=float, help="вымышленный прогноз CAL_H в долях")
    parser.add_argument("--cal-hb", type=float, help="вымышленный прогноз CAL_HB в долях")
    try:
        args = parser.parse_args(argv)
        scores = args.cal_h, args.cal_hb
        if scores == (None, None):
            cases = ((0.0, 0.0004), (0.0, EPS))
        elif None in scores or not all(isfinite(x) for x in scores):
            raise ValueError("Прогнозы")
        else:
            cases = (scores,)

        print("Учебный пример. Выбор B при прогнозе строго больше 1e-10")
        print("У обеих сторон покупки на 50% капитала и комиссия 5 б.п. капитала")
        for cal_h, cal_hb in cases:
            print()
            demo(cal_h, cal_hb)
    except Exception:
        print("STOP - параметры или расчет")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
