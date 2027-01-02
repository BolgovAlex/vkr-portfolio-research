"""Вклад состава, доли акций и комиссии в разницу конечного капитала США"""

import argparse, json, sys
from pathlib import Path
from r211.acceptance import report
from r211.acceptance.report import usd, pct


def message(case, year=None):
    s = case["summary"]
    lines = [
        f"{s['id']}  31.12.1996 - {report.date(s['end'])}, доли, {s['ready']} месяцев с выбором из {s['months']}",
        f"Капитал слева {usd(s['left'])} USD, справа {usd(s['right'])} USD. Разница {usd(s['delta'])} USD",
        f"Состав {usd(s['r'])} USD, доля {usd(s['q'])} USD, комиссия {usd(s['fee'])} USD",
        f"Доля и комиссия вместе {usd(s['q_fee'])} USD. Внешние границы по порядкам от {usd(s['q_fee_min'])} до {usd(s['q_fee_max'])} USD",
        f"Разность уплаченных комиссий {usd(s['paid'])} USD. Вклад оборота {usd(s['turnover_effect'])}, масштаба {usd(s['scale_effect'])} USD",
        f"Просадки по месяцам {pct(s['left_dd'])} / {pct(s['right_dd'])}, по концам отрезков {pct(s['left_sampled'])} / {pct(s['right_sampled'])}",
    ]
    if year is not None:
        r = segment(case, year)
        lines.extend(
            [
                f"На {report.date(r['date'])} за {r['months']} мес. разница изменилась на {usd(r['change'])} USD",
                f"Вклад этого отрезка в итог за {s['months']} мес. {usd(r['total'])} USD, в том числе выбор {usd(r['r'])} USD",
            ]
        )
    lines.append(
        "Сохраненные траектории. Денежные вклады усреднены по порядкам замены факторов и отрезков"
    )
    if s["months"] == 300:
        lines.append("FLAT с июля 2019 года включает нулевые изменения при пропусках")
    return "\n".join(lines) + "\n"


def segment(case, year):
    for row in case["years"]:
        if int(row["date"][:4]) == year:
            return row
    raise ValueError("год вне выбранного периода")


def main(argv):
    p = argparse.ArgumentParser(prog="vkr.py attribution", description=__doc__)
    p.add_argument(
        "pair",
        choices=("B-H", "H-M", "H-E"),
        help="B бустинг, H история, M Марковиц, E равные веса",
    )
    p.add_argument(
        "--flat", action="store_true", help="300 месяцев с условным продолжением"
    )
    p.add_argument(
        "--year", type=int, help="дополнительно показать отрезок указанного года"
    )
    group = p.add_mutually_exclusive_group()
    group.add_argument(
        "--html", type=Path, help="новая автономная страница со всеми сравнениями"
    )
    group.add_argument(
        "--json", action="store_true", help="суммы в USD, просадки в долях"
    )
    args = p.parse_args(argv)
    if args.html and (args.html.suffix.lower() != ".html" or args.year is not None):
        p.error("для отчета со всеми годами нужен новый файл .html без --year")
    try:
        data = json.loads((Path(__file__).parent / "output/data.json").read_bytes())
        key = ("FLAT" if args.flat else "STRICT") + "/" + args.pair
        c = data["cases"][key]
        if args.html:
            text = report.render(data, key)
            with args.html.open("x", encoding="utf-8", newline="\n") as out:
                out.write(text)
            print(args.html)
        elif args.json:
            selected = (
                c
                if args.year is None
                else dict(summary=c["summary"], year=segment(c, args.year))
            )
            print(json.dumps(selected, ensure_ascii=False))
        else:
            print(message(c, args.year), end="")
        return 0
    except FileExistsError:
        print("STOP файл уже существует", file=sys.stderr)
    except ValueError as exc:
        print("STOP", exc, file=sys.stderr)
    except (OSError, KeyError):
        print("STOP неполный комплект или каталог недоступен", file=sys.stderr)
    return 2
