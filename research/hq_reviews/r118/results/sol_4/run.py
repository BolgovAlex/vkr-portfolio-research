"""Публикация проверки условных цен, подач и порогов R118."""

import argparse
import csv
import json
import sys
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

# Прямой запуск с -I исключает каталог сценария из sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from analysis import UNKNOWN, bands, common_thresholds, coverage_summary, extrema, order_record, submission_summary
from panel import AUGUST_PRIOR, REPLACED, build

CYCLE = Path("research/hq_reviews/r118")
PRIOR = Path("research/hq_reviews/r117/shared")
BASE = "d8077784ba7c6fcd84a0175c562d8498d0bb674c"


def _n(value):
    return format(value, ",").replace(",", " ")


def _decimal(value, places):
    if value is None:
        return UNKNOWN
    return format(Decimal(value.numerator) / Decimal(value.denominator), f".{places}f").replace(".", ",")


def _machine(value):
    if value is None:
        return UNKNOWN
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, dict):
        return {key: _machine(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_machine(item) for item in value]
    return value


def evidence_gaps(summary):
    coverage = summary["coverage"]["ALL"]
    missing = summary["submissions"]["ABSENT_FILL_ROW"]
    return [
        {
            "phase": "BEFORE_SIGNAL", "scope": f"{coverage['active_keys']} выбранных ключей",
            "known": "Условная сигнальная отметка R80 и сохраненный состав",
            "missing_fields": "Время публикации версии до сигнала, датированные идентификатор выпуска и единица",
            "status": UNKNOWN,
            "effect": "Подтвердить причинную доступность цены для решения",
        },
        {
            "phase": "ORDER_EXECUTION_PRICE", "scope": f"{missing['orders']} подач без парной строки",
            "known": "Две одинаковые условные цены сессии и сохраненный лимит",
            "missing_fields": "Биржа или площадка, вид и время наблюдения, статус аукциона и исходная версия",
            "status": UNKNOWN,
            "effect": "Отделить дневную отметку от цены, доступной в нужной фазе",
        },
        {
            "phase": "MARKET_DEPTH", "scope": "Сохраненные подачи",
            "known": "Сторона, запрошенное количество и номинальный лимит",
            "missing_fields": "Датированный стакан по стороне, цены и объемы уровней, правила очереди и аукциона",
            "status": UNKNOWN,
            "effect": "Проверить доступный объем при лимите",
        },
        {
            "phase": "ACTUAL_EXECUTION", "scope": "Сохраненные подачи",
            "known": "Условные строки книги либо отсутствие парной строки",
            "missing_fields": "Связанные идентификаторы заявки и сделки, время, цена, объем, площадка и конечный статус заявки",
            "status": UNKNOWN,
            "effect": "Установить исполнение и причину отсутствия записи",
        },
    ]


def summarize(root, coverage, orders, common, budgets):
    return {
        "base_sha": BASE,
        "input_manifest": (CYCLE / "sol_4.sha256").as_posix(),
        "input_manifest_sha256": sha256((root / CYCLE / "sol_4.sha256").read_bytes()).hexdigest(),
        "coverage": coverage_summary(coverage),
        "submissions": submission_summary(orders),
        "common_price_direction_rows": len(common),
        "threshold_extrema": extrema(orders),
        "all_budget_counts": [row for row in budgets if row["universe"] == "ALL"],
        "historical_availability_before_decision": UNKNOWN,
        "actual_execution_and_missing_fill_cause": UNKNOWN,
        "market_depth": UNKNOWN,
        "selection_counterfactual_without_august_replacement": UNKNOWN,
        "wide_market_run": "STOP",
        "new_trading_authorized": False,
        "wind_requests": 0,
    }


def section(data, orders):
    panel = data["coverage"]["ALL"]
    selected = panel["signals_within_scope"]
    submissions = data["submissions"]
    whole = submissions["ALL"]
    prior = submissions["OUTSIDE_SELECTED"]
    absent = submissions["ABSENT_FILL_ROW"]
    aug = data["coverage"][REPLACED]
    aug_prior = data["coverage"][AUGUST_PRIOR]
    roots = data["threshold_extrema"]["ALL"]
    adverse = roots["ADVERSE"]["smallest_continuous_boundary"]
    favorable = roots["FAVORABLE"]["smallest_continuous_boundary"]
    adverse_tick = roots["ADVERSE"]["smallest_whole_cent_step"]
    favorable_tick = roots["FAVORABLE"]["smallest_whole_cent_step"]
    aug_edge = data["threshold_extrema"][REPLACED]["ANY"]["smallest_continuous_boundary"]
    example = next(order for order in orders if order.issue == 407 and order.fill_qty is None)

    lines = [
        "# Что уже можно проверить по ценам выбранных бумаг и сохраненных подач",
        "",
        f"В R79 проверены {panel['active_keys']} ключей отобранного состава и "
        f"{panel['keys'] - panel['active_keys']} ключа прежних выпусков, нужных на следующей сессии. "
        f"У всех {panel['active_keys']} пар выпуска и сигнала есть условная цена R80. "
        f"В выданной проекции S04 на тех же датах есть {selected['equal']} совпадающих цен и "
        f"{selected['r80_only']} ключей без цены S04. Время публикации версии до решения остается UNKNOWN",
        "",
        f"На следующей сессии обе условные цены известны и совпадают по всем {panel['next_session']['equal']} ключам, "
        f"включая {prior['keys']} ключа вне выбранного состава. К ним относятся {prior['orders']} подач на продажу. "
        f"Всего привязано {_n(whole['orders'])} подач на {whole['keys']} разных ключах года, выпуска и следующей сессии. "
        f"В {_n(whole['paired_fill_rows'])} строках есть условное исполнение с тем же подписанным количеством. "
        "Сохраненная цена этих строк совпадает с R80 и S04. Совпадение двух извлечений подтверждает "
        "численную сверку в проекции",
        "",
        f"У {absent['orders']} подач на {absent['keys']} ключах отсутствует парная строка исполнения. "
        f"Это {absent['buys']} заявки на покупку и {absent['sells']} на продажу. У всех {absent['both_fail_limit']} "
        "обе условные цены выходят за лимит. Например, у выпуска 407 на 01.02.2019 лимит покупки "
        f"{_decimal(example.limit, 2)} USD, обе цены {_decimal(example.r80_price, 2)} USD. "
        "Фактическое количество, цена сделки и причина отсутствия записи остаются UNKNOWN",
        "",
        "## Граница для одной общей цены",
        "",
        "Во всех книгах на одном ключе сдвигается одна цена P. Покупка проходит при P ≤ L, продажа при P ≥ L. "
        "Порог величины сдвига равен 10 000 × |L - P| / P б.п. Для ранее проходившей заявки границу надо "
        "строго пересечь, для непроходившей достаточно равенства. При выражении разрыва в центах первый "
        "неблагоприятный шаг равен floor(разрыв) + 1, первый благоприятный шаг равен ceil(разрыв)",
        "",
        f"Ближайшая строгая граница составляет {_decimal(adverse['threshold_bp'], 6)} б.п. "
        f"Это выпуск {adverse['issue']} на {adverse['execution']}, покупка с ценой "
        f"{_decimal(adverse['price_usd'], 2)} USD и лимитом {_decimal(adverse['limit_usd'], 2)} USD. "
        f"Цена должна подняться выше лимита, первый шаг составляет {adverse['first_step_cents']} цента. "
        f"Наименьший неблагоприятный шаг по всем заявкам равен {adverse_tick['first_step_cents']} центам "
        f"на другом ключе, выпуск {adverse_tick['issue']} на {adverse_tick['execution']}",
        "",
        f"Ближайшая нестрогая граница составляет {_decimal(favorable['threshold_bp'], 6)} б.п. "
        f"Это выпуск {favorable['issue']} на {favorable['execution']}, покупка с ценой "
        f"{_decimal(favorable['price_usd'], 2)} USD и лимитом {_decimal(favorable['limit_usd'], 2)} USD. "
        f"Снижение на {favorable['first_step_cents']} центов дает равенство лимиту. "
        f"Наименьший благоприятный шаг по всем заявкам равен {favorable_tick['first_step_cents']} центам "
        f"у выпуска {favorable_tick['issue']} на {favorable_tick['execution']}",
        "",
        "| Предел, б.п. | Ключи / заявки, любой сдвиг | Строгая граница, ключи / заявки | Нестрогая граница, ключи / заявки | Целые центы, ключи / заявки |",
        "| ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in data["all_budget_counts"]:
        if row["move_kind"] == "ANY":
            lines.append(
                f"| {row['budget_bp']} | {row['eligible_keys']} / {row['eligible_orders']} "
                f"| {row['strict_keys']} / {row['strict_orders']} | {row['nonstrict_keys']} / {row['nonstrict_orders']} "
                f"| {row['cent_grid_keys']} / {row['cent_grid_orders']} |"
            )
    lines.extend([
        "",
        "Счетчик ключей берет объединение направлений, а для одного направления число изменений считается "
        "при одной измененной цене всех книг. Шок - арифметическая чувствительность условного закрытия. "
        "Историческое проскальзывание, глубина и положение в очереди остаются UNKNOWN",
        "",
        "## Отдельная проверка замены августа 2021",
        "",
        f"В сигнале 31.08.2021 замененный состав содержит {aug['active_keys']} выпусков, на "
        f"{aug['signals_within_scope']['equal']} из них есть совпадающая цена S04 той же даты. "
        f"На закрытии 01.09.2021 цены совпадают на всех {aug['next_session']['equal']} ключах. "
        f"У {submissions[REPLACED]['orders']} подач этого состава обе проверки проходят лимит и существуют "
        f"сохраненные строки исполнения. Еще {aug_prior['keys']} выпусков прежнего состава с "
        f"{submissions[AUGUST_PRIOR]['orders']} подачами выделены отдельно. Ближайшая граница замененного набора "
        f"строгая, {_decimal(aug_edge['threshold_bp'], 6)} б.п. Сдвиг в пределах 100 б.п. оставляет все "
        "его проверки прежними. Состав и результат без замены UNKNOWN",
        "",
        "Для решения по выбранным бумагам еще нужны отметки времени публикации, а для исполнимости - "
        "данные об объеме на уровнях и условиях аукциона. Для подтверждения сделки требуется "
        "первичная связка заявки и исполнения. Сквозной расчет широкого рынка STOP",
        "",
        "[Цены по фазам](coverage.csv), [подачи без исполнения](absent_fills.csv), "
        "[общие пороги](common_thresholds.csv), [счетчики](bands.csv), [недостающие поля](evidence_gaps.csv)",
    ])
    return "\n".join(lines) + "\n"


def run(root, out):
    coverage, orders = build(root / CYCLE / "shared", root / PRIOR)
    common = common_thresholds(orders)
    budgets = bands(orders)
    summary = summarize(root, coverage, orders, common, budgets)
    tables = {
        "coverage": coverage,
        "order_checks": [order_record(order) for order in orders],
        "absent_fills": [order_record(order) for order in orders if order.fill_qty is None],
        "common_thresholds": common,
        "bands": budgets,
        "evidence_gaps": evidence_gaps(summary),
    }
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows({key: _machine(value) for key, value in row.items()} for row in rows)
    (out / "summary.json").write_text(
        json.dumps(_machine(summary), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary, orders), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run(args.root, args.out)
