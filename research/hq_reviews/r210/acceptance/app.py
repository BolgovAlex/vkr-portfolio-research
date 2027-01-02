"""Ведомость исполнения и запаса денег на сохраненном пути США"""

import argparse, json, sys
from pathlib import Path
from decimal import Decimal
from r210.acceptance import report


def select(data, b, bp, buffer):
    (head,) = (x for x in data["summary"] if x["book"] == b and x["bp"] == bp)
    rows = [x for x in data["rows"] if x["book"] == b and x["bp"] == bp]
    pairs = [
        x
        for x in data["pairs"]
        if b in x["pair"].split("-") and x["bp"] == bp and x["buffer_bp"] == buffer
    ]
    if len(rows) != 12 or len(pairs) != 2:
        raise ValueError("STOP неполная ведомость")
    return dict(
        summary=head,
        packets=rows,
        pairs=pairs,
        buffer_bp=buffer,
        unit="0.000001 USD",
        source="R67 2019-12-31..2020-12-30",
        scenario_from="2020-06-12",
    )


def money(n):
    return f"{Decimal(n) / 1000000:,.6f}".replace(",", " ").replace(".", ",")


def message(selected):
    h = selected["summary"]
    lines = [
        f"США, {h['book']} за 31.12.2019 - 30.12.2020. Ухудшение цены сделки до {h['bp']} б.п.",
        f"Дефицит без добавочного запаса на {h['short']} из 12 сигналов. Требуется до {money(h['required'])} USD",
        "Сигнал       Остаток после резерва, USD    Мин. акций    Вариант сокращения",
    ]
    for r in selected["packets"]:
        n = r["minimum"] if r["minimum"] is not None else "мало всех"
        lines.append(
            f"{r['signal']}   {money(r['remaining']):>25}    {str(n):>10}    {r['witness'] or '-'}"
        )
    lines += [
        "",
        f"Разница капитала по ценам при прежних количествах. Отдельный запас для проверки денег каждой книги {selected['buffer_bp'] * 10} USD",
    ]
    for p in selected["pairs"]:
        lines.append(
            f"{p['pair']} от {money(p['low'])} до {money(p['high'])} USD, все подачи обеспечены - {'да' if p['funded'] else 'нет'}"
        )
    lines.append(
        "С 12.06.2020 часть пути сценарная. Сокращения по сигналам независимы, новые сделки и доходность не рассчитаны"
    )
    return "\n".join(lines) + "\n"


def main(args):
    p = argparse.ArgumentParser(description=__doc__, prog="vkr.py statement")
    p.add_argument("html", type=Path, nargs="?", help="новый автономный файл .html")
    p.add_argument(
        "--book",
        choices=list("HBM"),
        default="B",
        help="H история, B бустинг, M Марковиц",
    )
    p.add_argument(
        "--bp",
        type=int,
        choices=(0, 1, 5, 10, 25, 50, 100, 250, 500),
        default=10,
        help="от цены сделки",
    )
    p.add_argument(
        "--buffer",
        type=int,
        choices=(0, 10, 25, 50, 100),
        default=0,
        help="только для сравнения пар, в б.п. от 100 000 USD",
    )
    p.add_argument("--json", action="store_true", help="суммы в миллионных долях USD")
    x = p.parse_args(args)
    if x.html and (x.json or x.html.suffix.lower() != ".html"):
        p.error("Для отчета нужен новый файл .html без --json")
    try:
        data = json.loads((Path(__file__).parent / "output/data.json").read_bytes())
        chosen = select(data, x.book, x.bp, x.buffer)
        if x.html:
            text = report.render(data, x.book, x.bp, x.buffer)
            with x.html.open("x", encoding="utf-8", newline="\n") as f:
                f.write(text)
            print(x.html)
        elif x.json:
            print(json.dumps(chosen, ensure_ascii=False))
        else:
            print(message(chosen), end="")
        return 0
    except FileExistsError:
        print("STOP файл уже существует", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError) as err:
        print("STOP", err, file=sys.stderr)
        return 2
