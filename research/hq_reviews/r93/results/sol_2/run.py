"""Воспроизведение статической проверки R92 и изолированного примера R93"""

import argparse
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from archived import YEARS, archive_histories, calendars
from capital_gap import HistoryError
from driver import MODELS, Rejected, compare, drive, require
from isolated_case import isolated_cash


BASE = "e16f714971df067268e9d08d941ba39650f3692f"
SPEC = Path("research/hq_reviews/r93")
AUTHOR_TESTS = 16


def input_hashes(root):
    manifest = SPEC / "sol_2.sha256"
    require((root / manifest).is_file(), str(manifest), "Опись отсутствует", "UNKNOWN")
    result = {}
    for line in (root / manifest).read_text(encoding="utf-8").splitlines():
        checksum, name = line.split(maxsplit=1)
        file = root / name
        require(file.is_file(), name, "Нет закрепленного входа", "UNKNOWN")
        require(sha256(file.read_bytes()).hexdigest() == checksum, name, "Хеш входа расходится")
        result[name] = checksum
    return result


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def probes(root, calendar):
    case = json.loads((root / SPEC / "shared/control_2019.json").read_text(encoding="utf-8"))
    start = calendar[0]["date"]

    def no_operation(request):
        raise AssertionError(f"Неожиданная операция {request['op']}")

    initial = {model: drive(dict(case, through=start), calendar, model, no_operation) for model in MODELS}
    absent = compare(initial)
    require(absent["status"] == "UNKNOWN" and absent["transitions"] == 0,
            "initial-only", "Начальную строку нельзя считать сравнением")
    bad = dict(case, through=case["signals"][start]["next_session"],
               template=dict(case["template"], forecasts=case["signals"][start]["forecasts"]))
    stopped = drive(bad, calendar, "H", no_operation)
    require(stopped["status"] == "STOP" and not stopped["days"], "bad-template", "Чужой шаблон принят")
    return dict(
        initial_only=dict(status=absent["status"], through=absent["last_date"], transitions=0,
                          initial_nav_differences_micro=absent["initial_nav_differences_micro"],
                          issues=absent["issues"]),
        old_template=dict(status=stopped["status"], stop_date=stopped["stop_date"],
                          stop_op=stopped["stop_op"], days=0, issues=stopped["issues"]),
    )


def usd(micro):
    if micro is None:
        return "UNKNOWN"
    token = format(Decimal(micro) / 1_000_000, "f")
    if "." in token:
        token = token.rstrip("0").rstrip(".")
    return token.replace(".", ",")


def section(archive, cash, illustration):
    indexed = {(row["year"], row["pair"]): row for row in archive}
    left, right = cash
    lines = [
        "## Что остается от разницы в капитале после совпадения позиций",
        "",
        "На общей дате две книги могут держать одни и те же целые количества и при этом иметь "
        "разный NAV. Для проверки отдельно сопоставляем словари целей, заявок и остатков, суммы "
        "прав, свободные деньги и NAV. На каждом подтвержденном закрытии сверяем разность H минус M "
        "или соответствующей пары с разностью переоценки входящих акций, новых прав и комиссий "
        "со знаком минус, накопленной с общего старта. Оплата старого права и приход выручки к расчету "
        "переносят стоимость в кассу. Сравнение за пределами последнего общего закрытия неизвестно",
        "",
        "### Проверка сохраненных таблиц R92",
        "",
        "Старые учебные истории H и M совпали в обеих сетках на всех 504 закрытиях и 24 сигналах. "
        "Для H-B и B-M цели и заявки различались на всех 12 сигналах каждого года. "
        "Каждое из 252 закрытий в каждом календаре дает одинаковое число позиций при разном составе. "
        "Следовательно, число позиций скрывает различие выпусков. Сопоставление прав R92 ограничено "
        "опубликованными суммами открытых требований, начислений и выплат. Свободные деньги равны "
        "кассе на закрытии за вычетом выплат этого же закрытия. [Хронология](archive_daily.csv)",
        "",
        "| Год | Граница H-B | Дата | Разность NAV, USD | Переоценка, USD | Новые права, USD | Минус комиссии, USD |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for year in YEARS:
        report = indexed[year, "H-B"]
        for label, key in (("Первое закрытие", "first_close"), ("Перед вторым сигналом", "before_second_signal"),
                           ("Общий конец", "last_common_close")):
            item = report["checkpoints"][key]
            values = [usd(item[name]) for name in ("nav_diff_micro", "cumulative_price_move_diff_micro",
                                                  "cumulative_earned_diff_micro", "cumulative_negative_fees_diff_micro")]
            lines.append(f"| {year} | {label} | {item['date']} | " + " | ".join(values) + " |")
    first = indexed["2019", "H-B"]
    dates = ", ".join(item["date"] for item in first["leader_changes"])
    lines.extend([
        "",
        f"В R92 на сетке 2019 лидер H-B менялся трижды, {dates}. "
        "На первом закрытии разность была -0,009069 USD за счет комиссии. "
        "Перед вторым сигналом разность стала +204,530931 USD, из которых +230,50 USD дали новые права, "
        "а цена и комиссия уменьшили разрыв. После первого расхождения точный ноль NAV для этой пары "
        "в сохраненных закрытиях не наблюдался. [Границы и статьи](archive_checkpoints.csv)",
        "",
        "### Изолированная проверка равных остатков",
        "",
        f"На {illustration['date']} в вымышленном состоянии у H было {left['previous_shares']} акций, "
        f"у M {right['previous_shares']}. Цена снизилась с 10 до 9,99 USD. H купил одну акцию, и обе книги "
        f"закрылись с {left['closing_shares']} акциями одного выпуска. Разность переоценки H-M дала "
        f"+{usd(illustration['price_move_diff_micro'])} USD, разность комиссий "
        f"{usd(illustration['negative_fees_diff_micro'])} USD. Разность NAV и свободных денег "
        f"составила {usd(illustration['nav_diff_micro'])} USD. Общее право на 1 200 USD осталось вне кассы",
        "",
        f"В отдельном расчете на {illustration['next_signal']} при тех же свободных деньгах обеим книгам "
        "задали желаемую покупку двух акций другого выпуска по лимиту 10 USD. С комиссией 3 б.п. "
        f"нужны {usd(left['full_reserve_micro'])} USD. У H было {usd(left['closing_free_cash_micro'])} USD, "
        f"у M {usd(right['closing_free_cash_micro'])} USD. При округлении вниз H финансирует "
        f"{left['fundable_shares']} акции, M {right['fundable_shares']} акцию. Заявки на этом сигнале "
        "не создавались. Даже при равных количествах объединение счетов изменило бы кассовый результат. "
        "[Кассовая граница](isolated_cash.csv)",
        "",
        "Проверка опирается на сохраненную учебную историю R92 и один изолированный пример со ставкой "
        "и условными ценами ZZ. Новый совместный результат R93 относится к сборке штаба. "
        "Из примера нельзя вывести преимущество политики или меру годового рыночного риска. "
        "[План R93](../../../PLAN.md)",
        "",
    ])
    return "\n".join(lines)


def report_tables(histories, example):
    daily, counts, milestones, chronology, episodes = [], [], [], [], []
    for report in histories:
        key = {name: report[name] for name in ("year", "pair")}
        daily.extend(report["rows"])
        counts.append(dict(key, transitions=report["transitions"], **report["counts"]))
        milestones.extend(dict(key, checkpoint=name, **row)
                          for name, row in report["checkpoints"].items())
        records = dict(report["first_difference"], quantities_reunited=report["first_quantities_reunited"],
                       nav_gap_closed=report["first_nav_gap_closed"])
        chronology.extend(dict(key, event=name, status=row["status"], date=row["date"],
                               confirmed_close=row["confirmed_close"])
                          for name, row in records.items())
        episodes.extend(dict(key, kind="LEADER_CHANGE", **row) for row in report["leader_changes"])
        episodes.extend(dict(key, kind="ZERO_RETURN", date=when, previous_leader_date="", leader="TIE",
                             nav_diff_micro=0) for when in report["zero_returns"])
    return dict(archive_daily=daily, archive_counts=counts, archive_checkpoints=milestones,
                archive_chronology=chronology, archive_episodes=episodes, isolated_cash=example)


def run(root, out):
    hashes = input_hashes(root)
    dates = calendars(root)
    history = archive_histories(root, dates)
    example, illustration = isolated_cash(root, dates["2019"])
    checks = probes(root, dates["2019"])
    tables = report_tables(history, example)
    out.mkdir()
    for name, rows in tables.items():
        write_csv(out / f"{name}.csv", rows)
    summary = dict(source_sha=BASE, input_sha256=hashes, author_tests=AUTHOR_TESTS, status="OK",
                   years=list(YEARS), archive_source="R92_PUBLISHED_SYNTHETIC",
                   archive=[{key: value for key, value in item.items() if key != "rows"} for item in history],
                   isolated=illustration, probes=checks, outputs={name: len(rows) for name, rows in tables.items()},
                   integrated_r93="HQ_ONLY")
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(history, example, illustration), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    try:
        run(args.root.resolve(), args.out.resolve())
    except (Rejected, HistoryError) as error:
        refusal = (dict(status=error.status, issues=error.issues) if isinstance(error, Rejected)
                   else dict(status="STOP", issues=[dict(key=error.key, reason=str(error))]))
        print(json.dumps(refusal, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
