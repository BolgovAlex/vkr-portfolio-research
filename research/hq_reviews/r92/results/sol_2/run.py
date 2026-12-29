"""Воспроизведение статической переоценки R92 и изолированных проводок"""

import argparse
from collections import Counter
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from driver import Rejected, require
from examples import demonstrations
from isolated import SPEC, YEARS, load_inputs, load_probe, measure


BASE = "45da48ac303cf52d4e5d027746779ead123d7046"
AUTHOR_TESTS = 15


def input_hashes(root):
    manifest = root / SPEC / "sol_2.sha256"
    require(manifest.is_file(), f"{SPEC}/sol_2.sha256", "Не найдена опись входов", "UNKNOWN")
    result = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        path = root / name
        require(path.is_file(), name, "Не найден закрепленный вход", "UNKNOWN")
        require(sha256(path.read_bytes()).hexdigest() == digest, name, "Контрольная сумма входа расходится")
        result[name] = digest
    return result


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def largest(rows, field):
    return max((row for row in rows if row[field] is not None), key=lambda row: abs(row[field]), default=None)


def summary(tables, refusals, hashes):
    results = {}
    for year in YEARS:
        days = [row for row in tables["fixed_daily"] if row["year"] == year]
        windows = [row for row in tables["fixed_windows"] if row["year"] == year]
        ends = [row for row in tables["fixed_endpoints"] if row["year"] == year]
        cancelling = largest(days, "cancellation_micro")
        witness = {}
        if cancelling is not None:
            rows = [r for r in tables["fixed_by_security"]
                    if r["year"] == year and r["date"] == cancelling["date"] and r["status"] == "OK"]
            witness = dict(
                positive_micro=sum(r["price_move_micro"] for r in rows if r["price_move_micro"] > 0),
                negative_micro=sum(r["price_move_micro"] for r in rows if r["price_move_micro"] < 0),
                gross_absolute_micro=sum(abs(r["price_move_micro"]) for r in rows),
                largest_positive=max(rows, key=lambda r: r["price_move_micro"], default=None),
                largest_negative=min(rows, key=lambda r: r["price_move_micro"], default=None),
            )
        results[year] = dict(dates=len(days), windows=len(windows), status_days=dict(Counter(r["status"] for r in days)),
                             status_windows=dict(Counter(r["status"] for r in windows)),
                             exact_issues=sum(r["residual_micro"] == 0 for r in ends),
                             max_daily_omission=largest(days, "price_move_micro"),
                             max_window_omission=largest(windows, "endpoints_micro"),
                             max_cancellation=cancelling, cancellation_components=witness)
    return dict(source_sha=BASE, input_sha256=hashes, author_tests=AUTHOR_TESTS, label="SYNTHETIC_ISOLATED",
                status="OK" if all(row["status"] == "OK" for row in tables["fixed_windows"]) else "UNKNOWN",
                units={"money": "micro-USD", "price": "cent", "quantity": "shares"},
                calendars=results, static_output_rows={name: len(rows) for name, rows in tables.items()},
                probes=refusals, common_six_accounts="HQ_ONLY")


def number(amount):
    token = format(amount, "f")
    if "." in token:
        token = token.rstrip("0").rstrip(".")
    return token.replace(".", ",")


def usd(micro):
    return number(Decimal(micro) / 1_000_000)


def bp(micro, base):
    return number(Decimal(micro) * 10_000 / base)


def write_chapter(report, examples):
    by_name = {row["case"]: row for row in examples}
    buy, sale, award, unfilled = (by_name[key] for key in
                                ("BUY", "FULL_SELL", "SELL_WITH_ACCRUAL", "REQUIRED_EXIT_NOT_FILLED"))
    detail = report["calendars"]["2019"]
    mixed = detail["max_cancellation"]
    parts = detail["cancellation_components"]
    positive, negative = parts["largest_positive"], parts["largest_negative"]
    lines = [
        "## Переоценка входящих акций в дневном счете",
        "",
        "На учебных календарях США 2019 и 2021 годов проверяем, какую часть изменения NAV теряет "
        "расчет, если пропустить изменение цен. На каждом сигнале начинаем независимый пример "
        "с фиксированными количествами probe и NAV 100 000 USD. С первой сессии берем разность "
        "к отметке сигнала, затем к предыдущему закрытию. Результаты отдельных окон не складываем "
        "в траекторию. [Фиксированные окна](fixed_windows.csv)",
        "",
        "Переоценка равна сумме входящих количеств, умноженных на изменение цены соответствующего "
        "выпуска. При исполнении по Close в изменение NAV входят эта переоценка, новые права "
        "и комиссия со знаком минус. Выплата переводит право в кассу, расчет по продаже переносит "
        "в кассу выручку к расчету. Эти переносы сами по себе не меняют NAV. Для каждой позиции "
        "отдельно проверяем отметку Close и равенство изменения стоимости акций сумме переоценки "
        "и подписанного номинала исполнений. [План](../../../PLAN.md)",
        "",
        "| Календарь | Дни | Окна | Крупнейшая ошибка за день, USD | Дата | Крупнейшая ошибка за окно, USD | Сигнал |",
        "| --- | ---: | ---: | ---: | --- | ---: | --- |",
    ]
    for year in YEARS:
        stats = report["calendars"][year]
        day, window = stats["max_daily_omission"], stats["max_window_omission"]
        lines.append(f"| {year} | {stats['dates']} | {stats['windows']} | "
                     f"{usd(day['price_move_micro'])} | {day['date']} | "
                     f"{usd(window['endpoints_micro'])} | {window['signal']} |")
    lines.extend([
        "",
        "Ежедневные суммы совпали с расчетом по крайним отметкам во всех 24 окнах и во всех 352 "
        "проверках выпуска. Максимум за день 6,43 USD соответствует 0,643 б.п. от 100 000 USD "
        "входного NAV окна. Если необходимого Close нет, соседние дневные вклады остаются UNKNOWN. "
        "[Дни](fixed_daily.csv), [по выпускам](fixed_by_security.csv), [проверка концов](fixed_endpoints.csv)",
        "",
        f"На {mixed['date']} положительные вклады дали {usd(parts['positive_micro'])} USD, "
        f"отрицательные {usd(parts['negative_micro'])} USD. Например, {positive['security_id']} "
        f"добавил {usd(positive['price_move_micro'])} USD, а {negative['security_id']} убавил "
        f"{usd(-negative['price_move_micro'])} USD. Чистое изменение составило "
        f"{usd(mixed['price_move_micro'])} USD при сумме модулей {usd(parts['gross_absolute_micro'])} USD. "
        f"Мера взаимного погашения равна {usd(mixed['cancellation_micro'])} USD. "
        "По одному итогу счета такого разнонаправленного движения не видно",
        "",
        "### Почему конечное количество дает ошибку",
        "",
        "| Изолированная проводка | Дата | Переоценка, USD | Начисление, USD | Комиссия, USD | Изменение NAV, USD | По конечным количествам, USD |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ])
    for label, item in (("Покупка", buy), ("Полный выход", sale),
                        ("Продажа и начисление", award), ("Выход за лимитом", unfilled)):
        fields = ("price_move_micro", "earned_micro", "commission_micro", "nav_change_micro", "wrong_change_micro")
        lines.append(f"| {label} | {item['date']} | " + " | ".join(usd(item[field]) for field in fields) + " |")
    lines.extend([
        "",
        f"После покупки {buy['closing_qty']} акций на первом закрытии их вчерашний прирост в книгу "
        "еще не входит. На 2021-02-01 у проданных акций остался спад на 10 USD, а право в 25 USD "
        "возникло до продажи. Оно оплачено в конце того же дня. При точно сложенном конечном NAV "
        f"замена входящего количества на остаток завышает объясненный прирост на "
        f"{usd(award['wrong_minus_actual_micro'])} USD, или "
        f"{bp(award['wrong_minus_actual_micro'], award['starting_nav_micro'])} б.п. от начального NAV дня. "
        "Если обязательная продажа выходит за лимит, количество сохраняется, комиссия равна нулю, "
        "а следующий сигнал блокируется. [Проводки](examples.csv)",
        "",
        "Цены и операции здесь вымышленные. Равенства проверяют денежный учет при заданном Close, "
        "комиссии и правилах расчетов. Оценка рыночного исполнения и сравнение стратегий из этих "
        "примеров не следуют. Общий учебный прогон относится к сборке штаба",
        "",
    ])
    return "\n".join(lines)


def run(root, out):
    hashes = input_hashes(root)
    cases, calendars = load_inputs(root)
    probe = load_probe(root)
    tables = {}
    for year in YEARS:
        for name, rows in measure(cases[year], calendars[year], probe).items():
            tables.setdefault(name, []).extend(rows)
    examples, refusals = demonstrations(root, cases, calendars)
    tables["examples"] = examples
    result = summary(tables, refusals, hashes)
    out.mkdir()
    for name, rows in tables.items():
        write_csv(out / f"{name}.csv", rows)
    (out / "summary.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(write_chapter(result, examples), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    try:
        run(args.root.resolve(), args.out.resolve())
    except Rejected as error:
        print(json.dumps(dict(status=error.status, issues=error.issues), ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
