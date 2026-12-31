"""Счетчики ценового допуска R150 на фиксированных целых заявках"""

from collections import Counter
import csv
import json
from pathlib import Path
import sys


GRID = (0, 1, 10, 100)
SOURCE = ("FULL", "PARTIAL", "UNKNOWN", "INACTIVE", "STOP")
RESULT = ("STOP", "BOUND", "CAPPED")
CELLS = ("both", "k_only", "j_only", "neither")


def _counts(keys):
    return dict.fromkeys(keys, 0)


def _empty(feed):
    return {
        "coverage": {arm: _counts(SOURCE) for arm in feed.ARMS},
        "arms": {
            name: {
                arm: dict(
                    evaluated=0, sales=0, status=_counts(RESULT),
                    grid={
                        str(bp): dict(passed=0, sales_passed=0, lost_from_zero=0, multiple=0,
                                      reasons=_counts(feed.CHECKS))
                        for bp in GRID
                    },
                )
                for arm in feed.ARMS
            }
            for name in feed.USABLE
        },
        "pairs": {
            name: dict(status="UNKNOWN", evaluated=0, grid={str(bp): _counts(CELLS) for bp in GRID})
            for name in ("full_with_sales", "all_full")
        },
    }


def _trial(api, row, arm):
    tested = api._constraints(row, arm)
    if tested is None:
        return None

    lines, sales = tested
    edge = api._buffer(lines)
    bp = edge["bp"]
    failed = {str(level): api._failed(lines, level) for level in GRID}
    if any((not reasons) != (bp is not None and int(level) <= bp) for level, reasons in failed.items()):
        raise ValueError("Граница и сетка расходятся")
    if bp is not None and (
        api._failed(lines, bp) or (bp < api.MAX_BP and not any(
            line.erosion > 0 and bp * line.erosion == api.BP * line.margin for line in lines
        ))
    ):
        raise ValueError("Граница не является допустимым касанием")
    return dict(status=edge["status"], sales=sales, failed=failed)


def _accumulate(book, row, trials):
    coverage = {arm: row["plans"][arm]["status"] for arm in trials}
    for arm, trial in trials.items():
        name = coverage[arm]
        book["coverage"][arm][name] += 1
        if trial is None:
            continue
        result = book["arms"][name][arm]
        result["evaluated"] += 1
        result["sales"] += trial["sales"]
        result["status"][trial["status"]] += 1
        initial = not trial["failed"]["0"]
        for level, failed in trial["failed"].items():
            counts = result["grid"][level]
            if not failed:
                counts["passed"] += 1
                counts["sales_passed"] += trial["sales"]
            elif level == "0" or initial:
                counts["lost_from_zero"] += initial
                counts["multiple"] += len(failed) > 1
                for reason in failed:
                    counts["reasons"][reason] += 1

    if row["ready"] and all(status == "FULL" for status in coverage.values()):
        scenarios = [book["pairs"]["all_full"]]
        if any(trial["sales"] for trial in trials.values()):
            scenarios.append(book["pairs"]["full_with_sales"])
        for pair in scenarios:
            pair["evaluated"] += 1
            pair["status"] = "OK"
            for level, counts in pair["grid"].items():
                k, j = (not trials[arm]["failed"][level] for arm in ("K", "J"))
                cell = "both" if k and j else "k_only" if k else "j_only" if j else "neither"
                counts[cell] += 1


def analyze(rows, api, feed):
    dates = {book: [] for book in feed.BOOKS}
    books = {book: _empty(feed) for book in feed.BOOKS}
    for row in rows:
        feed.require("r" not in row, "Поле исхода в потоке сигнала")
        key = row["book"]
        dates[key].append(row["day"])
        trials = {arm: _trial(api, row, arm) for arm in feed.ARMS}
        _accumulate(books[key], row, trials)

    for key, book in books.items():
        feed.require(tuple(dates[key]) == feed.DAYS, "Календарь")
        for arm, statuses in book["coverage"].items():
            feed.require(sum(statuses.values()) == len(feed.DAYS), "Покрытие")
            for name in feed.USABLE:
                result = book["arms"][name][arm]
                feed.require(
                    result["evaluated"] == statuses[name] == sum(result["status"].values())
                    and (
                        result["status"]["STOP"] + result["grid"]["0"]["passed"]
                        == result["evaluated"]
                    )
                    and result["status"]["CAPPED"] == result["grid"]["100"]["passed"],
                    "Счетчики допуска",
                )
                feed.require(
                    all(
                        result["grid"]["0"]["passed"] == probe["passed"] + probe["lost_from_zero"]
                        and probe["sales_passed"] <= result["sales"]
                        for probe in result["grid"].values()
                    ),
                    "Счетчики потери допуска",
                )
        for pair in book["pairs"].values():
            feed.require(
                all(sum(cells.values()) == pair["evaluated"] for cells in pair["grid"].values()),
                "Парные знаменатели",
            )

    return dict(
        status="OK",
        signals_per_book=len(feed.DAYS),
        price_stress_bp=list(GRID),
        fee_bp_per_side=10,
        actual_fills="UNKNOWN",
        market_depth="UNKNOWN",
        annual_var="UNKNOWN",
        books=books,
    )


def _pair_table(books):
    lines = [
        "| Счет | Полные пары с продажей | Сдвиг, б.п. | Оба | Только K | Только J | Ни один |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, book in books.items():
        pair = book["pairs"]["full_with_sales"]
        denom = pair["evaluated"]
        if not denom:
            lines.append(f"| {name} | 0 | весь диапазон | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN |")
        else:
            for bp, cells in pair["grid"].items():
                values = " | ".join(str(cells[key]) for key in CELLS)
                lines.append(f"| {name} | {denom} | {bp} | {values} |")
    return lines


def section(summary):
    books = summary["books"]
    pairs = [book["pairs"]["full_with_sales"] for book in books.values()]
    n = sum(pair["evaluated"] for pair in pairs)
    at_zero = sum((Counter(pair["grid"]["0"]) for pair in pairs), Counter())
    at_max = sum((Counter(pair["grid"]["100"]) for pair in pairs), Counter())
    if n:
        headline = (
            f"В основной выборке {n} полных пар с продажей хотя бы в одном плане. "
            f"При 0 б.п. допуск получили K в {at_zero['both'] + at_zero['k_only']} случаях "
            f"и J в {at_zero['both'] + at_zero['j_only']} случаях. При 100 б.п. "
            f"допуск сохранился у K в {at_max['both'] + at_max['k_only']} случаях "
            f"и у J в {at_max['both'] + at_max['j_only']} случаях"
        )
    else:
        headline = "Парный вывод имеет статус UNKNOWN, полных пар с продажей нет"

    coverage_totals = {
        arm: sum((Counter(book["coverage"][arm]) for book in books.values()), Counter())
        for arm in ("K", "J")
    }
    full_coverage = " и ".join(
        f"{arm} в {counts['FULL']} из {sum(counts.values())} состояний"
        for arm, counts in coverage_totals.items()
    )
    lines = [
        "# Запас цены при недопродаже одной акции",
        "",
        headline,
        "",
        f"Полное ценовое покрытие получено для {full_coverage}. "
        "Вывод относится к этому покрытию. На условных целых позициях по "
        "106 общим сигналам трех счетов США сравниваются "
        "фиксированные заявки K и J. К покупкам и продажам текущего состава "
        "применено одно неблагоприятное смещение от отметки. Проверены 1, 10 и "
        "100 б.п., то есть 0,01%, 0,10% и 1% цены. Отметки, подтвержденные "
        "обязательные выходы e и стоимость будущего выхода сохраняются. "
        "Покупки резервируются до поступления выручки",
        "",
        *_pair_table(books),
        "",
        "| Покрытие | План | Допуск при 0 б.п. | Потеря допуска при 1 б.п. | "
        "При 10 б.п. | При 100 б.п. |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for coverage in ("FULL", "PARTIAL"):
        for arm in ("K", "J"):
            items = [b["arms"][coverage][arm] for b in books.values()]
            eligible = sum(item["evaluated"] for item in items)
            start = sum(item["grid"]["0"]["passed"] for item in items)
            losses = [
                sum(item["grid"][str(bp)]["lost_from_zero"] for item in items) for bp in GRID[1:]
            ]
            lines.append(
                f"| {coverage} | {arm} | {start} из {eligible} | "
                f"{losses[0]} | {losses[1]} | {losses[2]} |"
            )

    lines += [
        "",
        "Знаменатель потерь - планы с допуском при нулевом сдвиге. PARTIAL "
        "оценивает только известную часть пакета. В главную пару входят только "
        "активные FULL обоих планов с продажей в текущем составе хотя бы у одного. "
        "Счетчики по всем полным парам и по собственным планам с продажами "
        "приведены в [summary.json](summary.json)",
        "",
        "| Сдвиг, б.п. | Касса | D₁ | D₂ | Лимит выпуска | Лимит акций |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    full_reasons = {}
    for bp in GRID[1:]:
        reasons = sum((
            Counter(b["arms"]["FULL"][arm]["grid"][str(bp)]["reasons"])
            for b in books.values() for arm in ("K", "J")
        ), Counter())
        full_reasons[bp] = reasons
        values = " | ".join(str(reasons[key]) for key in ("free", "due", "remaining", "issuer", "stocks"))
        lines.append(f"| {bp} | {values} |")

    lost_at_max = sum(
        b["arms"]["FULL"][arm]["grid"]["100"]["lost_from_zero"]
        for b in books.values() for arm in ("K", "J")
    )
    lines += [
        "",
        f"При 100 б.п. свободной кассы не хватило у {full_reasons[100]['free']} из "
        f"{lost_at_max} полных пакетов, потерявших исходный допуск",
        "",
        "Причины показаны для FULL, потерявших допуск. Один план может попасть "
        "в несколько столбцов. Отказы уже при нулевом сдвиге учтены отдельно "
        "как STOP. Частичные пакеты, причины по счетам и знаменатели приведены "
        "в [stress.csv](stress.csv)",
        "",
        "После исполнения покупок в полном объеме запас минимален. Сокращение "
        "исполненной покупки освобождает ее стоимость с комиссией, уменьшает "
        "позицию и повышает капитал после расходов. Для обоих сроков защиты "
        "и общего лимита 80% в худшем случае в каждой продаже остается одна "
        "акция. Ее чистая выручка при продаже была бы больше стрессовой оценки "
        "остатка. Для лимита 10% по выпуску в худшем случае остается одна акция "
        "только этого выпуска. Комиссии по полностью исполненным остальным "
        "продажам тогда уменьшают капитал для расчета лимита",
        "",
        "Пусть f = 0,001, s - относительный сдвиг, P - покупки, L - продажи "
        "текущего состава по отметке, d - сумма непроданных акций по отметке "
        "в данном сочетании, все в долях входящего счета. Покупка обходится "
        "в (1 + f)(1 + s) от отметки, чистая продажа приносит (1 − f)(1 − s). Запас кассы "
        "уменьшается на s(1 + f)P. Капитал после расходов уменьшается на "
        "s[(1 + f)P + (1 − f)(L − d)]. Этот член целиком вычитается из запасов "
        "D₁ и D₂, с множителем 0,8 из общего лимита и с множителем 0,1 из "
        "лимита выпуска. После стресса следующая ликвидация остается по исходной "
        "ценовой конвенции с комиссией f. Для выпуска проверяется собственное d, "
        "поэтому граница учитывает возможную смену связывающей бумаги",
        "",
        "Точный порог равен минимуму отношений начального запаса к его "
        "положительной скорости убывания, с верхом 100 б.п. Касание включено. "
        "При допустимости ровно 100 б.п. статус CAPPED. Отрицательный запас "
        "при нуле дает STOP уже до смещения",
        "",
        "Вымышленный пример. Капитал 100 000 USD, в бумаге 8 акций по 1 500 USD, "
        "заявка продает 2 акции. Иных позиций и заявок нет. Оба срока требуют "
        "75% капитала. В дробном сценарии с недоисполнением 1% заявки остается "
        "6,02 акции, или 9,03% входящего капитала. Пакет сохраняет допуск "
        "даже при сдвиге цены "
        "продажи на 100 б.п. Если может остаться одна акция, в портфеле 7 "
        "акций, или 10,50% входящего капитала. Лимит нарушается уже при "
        "нулевом сдвиге. В обоих случаях комиссия считается по исполненной "
        "части заявки",
        "",
        "Допуск относится к разовому пакету с условной отметкой сигнала и "
        "гарантированным поступлением исполненной выручки к следующей оценке. "
        "Фактическое время публикации отметки неизвестно. "
        "Глубина стакана, вероятность исполнения и годовой VaR имеют статус UNKNOWN",
        "",
    ]
    return "\n".join(lines)


def write(out, summary):
    out.mkdir(parents=True, exist_ok=False)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    fields = (
        "book", "coverage", "arm", "bp", "evaluated", "sales", "passed", "sales_passed",
        "lost_from_zero", "multiple", "free", "due", "remaining", "issuer", "stocks",
    )
    with (out / "stress.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for book, data in summary["books"].items():
            for coverage, arms in data["arms"].items():
                for arm, result in arms.items():
                    for level, probe in result["grid"].items():
                        metrics = {k: v for k, v in probe.items() if k != "reasons"}
                        writer.writerow(dict(
                            book=book, coverage=coverage, arm=arm, bp=level, evaluated=result["evaluated"],
                            sales=result["sales"], **metrics, **probe["reasons"],
                        ))
    (out / "section.md").write_text(section(summary), encoding="utf-8")


def main(argv):
    repo, out, data = (Path(arg).resolve() for arg in argv)
    if out.exists() or out.is_relative_to(repo):
        raise ValueError("Нужен новый выход вне репозитория")
    sys.path.insert(0, str(repo / "research" / "hq_reviews"))
    from r150 import feed
    from r150.results.sol_4 import api

    rows = tuple(feed.walk(data))
    write(out, analyze(rows, api, feed))


if __name__ == "__main__":
    main(sys.argv[1:])
