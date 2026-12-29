"""Публикация точных таблиц и раздела ВКР для Sol 1"""

import csv
import json
import sys
from collections import Counter
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analyze_r98 import analyze
from cash_math import CONTROL_BP, FEE_BP, MAX_BP, MICRO_PER_USD, START_MICRO
from r98_archive import BASE_SHA, read_archive


def csv_out(path, records):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def json_number(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def number(value, digits=2):
    if value is None:
        return "-"
    value = Fraction(value)
    with localcontext() as ctx:
        ctx.prec = 48
        amount = Decimal(value.numerator) / Decimal(value.denominator)
        return f"{amount:,.{digits}f}".replace(",", " ").replace(".", ",")


def money(micro, digits=2):
    return number(Fraction(micro, MICRO_PER_USD), digits) if micro is not None else "-"


def filter_keys(row, names):
    return {key: row[key] for key in names}


def summarize(books, hashes, cash, buffers, annual, omission):
    orders = [order for book in books for packet in book.packets for order in packet.orders]
    affected = [row for row in cash if row["unknown_buy_orders"]]
    changed = [row for row in affected if row["discrete_boundary_changed"]]
    changed_linear = [row for row in affected if row["continuous_boundary_changed"]]
    witness = max(changed, key=lambda row: row["omitted_reserve_micro"], default=None)
    at_ten = [row for row in buffers if row["bp"] == 10]
    maxima = {}
    for rate in CONTROL_BP:
        rows = [row for row in buffers if row["bp"] == rate and row["buffer_micro"] is not None]
        largest = max((row["buffer_micro"] for row in rows), default=None)
        maxima[str(rate)] = dict(
            buffer_micro=largest,
            books=[f'{row["year"]}/{row["model"]}' for row in rows if row["buffer_micro"] == largest],
        )
    return dict(
        revision=BASE_SHA, inputs_sha256=hashes, controls_bp=CONTROL_BP,
        fee_bp=FEE_BP, rate_last_bp=MAX_BP, start_cash_micro=START_MICRO,
        scope="US_ARCHIVE_STATIC",
        market_state=dict(new_trading_runs=0, new_decisions="STOP", actual_execution="UNKNOWN",
                          actual_settled_cash="UNKNOWN", annual_result_under_changed_decisions="UNKNOWN"),
        counts=dict(
            cash_rows=len(cash), buffer_rows=len(buffers), books=len(annual),
            reconciled_control_rows=len(buffers) * 12,
            submissions=len(orders), recorded=sum(o.filled is not None for o in orders),
            unknown_executions=sum(o.filled is None for o in orders),
            signal_daily_cash_mismatches=sum(c["cash_micro"] != c["day_cash_micro"] for c in cash),
            sale_cleared_packets=sum(p.sale_status == "CLEARED" for book in books for p in book.packets),
            no_recorded_sale_packets=sum(
                p.sale_status == "NO_RECORDED_SALE" for book in books for p in book.packets
            ),
            cash_statuses=dict(Counter(row["status"] for row in cash)),
            continuous_statuses=dict(Counter(row["continuous_status"] for row in cash)),
            cash_endpoints_equal_joint=sum(
                row["last_bp"] is not None and row["last_bp"] == row["joint_last_bp"] for row in annual
            ),
            diagnostic_buffer_rows=sum(row["scope_book"] == "DIAGNOSTIC_AT_OR_AFTER_STOP" for row in buffers),
        ),
        per_book=annual,
        buffer_at_10=[
            filter_keys(row, ("year", "model", "buffer_micro", "continuous_buffer_micro",
                              "rounding_buffer_micro", "buffer_usd", "buffer_bp_of_start",
                              "rounding_buffer_usd", "rounding_buffer_bp_of_start",
                              "rounding_share_of_discrete", "first_fail_signal", "binding_signal",
                              "scope_book", "scope_year"))
            for row in at_ten
        ],
        max_buffer_by_bp=maxima,
        unknown_buy_omission=dict(
            orders=len(omission), packets=len(affected),
            changed_discrete_packet_boundaries=len(changed),
            changed_continuous_packet_boundaries=len(changed_linear),
            changed_annual_discrete_boundaries=sum(
                (row["status"], row["last_bp"])
                != (row["status_without_unknown_buys"], row["last_bp_without_unknown_buys"])
                for row in annual
            ),
            changed_annual_continuous_boundaries=sum(
                (row["continuous_status"], row["continuous_bp"])
                != (row["continuous_status_without_unknown_buys"], row["continuous_bp_without_unknown_buys"])
                for row in annual
            ),
            changed_discrete_buffers=sum(
                row["omission_understates_buffer_micro"] not in (0, None) for row in buffers
            ),
            changed_continuous_buffers=sum(
                row["continuous_buffer_micro"] != row["continuous_buffer_without_unknown_buys_micro"]
                for row in buffers
            ),
            witness=witness,
        ),
        price_obstacle_before_cash=[
            filter_keys(row, ("year", "model", "bp", "first_joint_stop_date", "first_joint_stop_reasons",
                              "first_fail_signal"))
            for row in buffers if row["first_joint_stop_reasons"].startswith("PRICE")
            and row["first_fail_stage_book"] == "AFTER_FIRST_STOP"
        ],
    )


def section(cash, buffers, annual, summary):
    book_table = [
        "| Год | Книга | С центом, б.п. | Непрерывно, б.п. | Определяющий сигнал |",
        "| ---: | :---: | ---: | ---: | :--- |",
    ]
    for row in annual:
        book_table.append(
            f'| {row["year"]} | {row["model"]} | {number(row["last_bp"], 4)}'
            f' | {number(row["continuous_bp"], 4)} | {row["limiting_signals"] or "-"} |'
        )
    buffer_table = [
        "| Год | Книга | Запас, USD | Запас, б.п. от 100 тыс. USD | Непрерывно, USD | Из-за цента, USD |",
        "| ---: | :---: | ---: | ---: | ---: | ---: |",
    ]
    for row in summary["buffer_at_10"]:
        buffer_table.append(
            f'| {row["year"]} | {row["model"]} | {money(row["buffer_micro"], 6)}'
            f' | {number(row["buffer_bp_of_start"], 7)}'
            f' | {money(row["continuous_buffer_micro"], 6)}'
            f' | {money(row["rounding_buffer_micro"], 6)} |'
        )

    peak = max((row for row in buffers if row["bp"] == 10), key=lambda row: row["buffer_micro"])
    peak_annual = next(row for row in annual if (row["year"], row["model"]) == (peak["year"], peak["model"]))
    witness = summary["unknown_buy_omission"]["witness"]
    tie = next(row for row in cash if (row["jumping_price_count"] or 0) > 1)
    counts = summary["counts"]
    unknown = summary["unknown_buy_omission"]

    return f"""# Кассовая граница сохраненных заявок

## Цена, комиссия и резерв

В трех условных годовых стартах США по 100 000 USD проверены прежние количества H, B и M. На сигнале t сравниваются свободная касса Cₜ и резерв Rₜ всех поданных покупок по их лимитам с комиссией 3 б.п. Право на выплату и ожидаемая выручка не прибавляются к кассе сигнала. Из Cₜ вычитается лишь добавочный расход исполнений прежних партий. Для {counts["sale_cleared_packets"]} партий с продажами штабная проекция подтверждает обнуление выручки к расчету, у {counts["no_recorded_sale_packets"]} первых партий запись продажи отсутствует. Касса сигнала совпала с дневной на всех {counts["cash_rows"]} датах книги

Для записанного количества qᵢ, цены pᵢ в центах и ставки b в базисных пунктах денежный запас в микро-USD равен

$$
S_t(b)=C_t-R_t-\\sum_{{i\\in P_t}} |q_i|\\bigl(10000+3\\,\\mathrm{{sgn}}(q_i)\\bigr)
\\left\\lceil p_i b/10000\\right\\rceil
$$

Здесь Pₜ содержит только исполнения, состоявшиеся до сигнала t. На покупке цент повышает номинал и комиссию. На продаже цент снижает чистую выручку, при этом комиссия уменьшается. Оба множителя положительны, поэтому Sₜ не возрастает. В непрерывной проверке потолок заменяется на pᵢb/10000. Тогда наклон расхода aₜ постоянен, а при aₜ>0 граница равна (Cₜ−Rₜ)/aₜ с отсечением на 200 б.п. Если граница внутри диапазона, запас в самой точке нулевой, а через ε б.п. равен −aₜε. При aₜ=0 исходный запас сохраняется. Отрицательный исходный запас исключает и нулевую ставку

В точке b=10000k/pᵢ добавка еще равна k центам. Сразу справа она равна k+1 для всех цен с целым pᵢb/10000. Значение для остальных цен сохраняется. Равенство Sₜ=0 проходит проверку. Точная включенная граница найдена там, где запас в самой точке неотрицателен, а правый запас отрицателен. Например, у {tie["model"]} на сигнале {tie["signal"]} при {tie["last_bp"]} б.п. одновременно меняются две цены. Запас составляет {money(tie["slack_at_bp_micro"], 6)} USD в точке и {money(tie["slack_right_micro"], 6)} USD сразу справа. Верхние 200 б.п. у {counts["cash_statuses"].get("FULL", 0)} партий означают прохождение всего изученного диапазона. Для них правая проверка лежит за пределом расчета. [Точные границы и запасы](cash.csv)

## Какой сигнал ограничивает книгу

{chr(10).join(book_table)}

Кассовый предел всей книги равен минимуму пределов ее 12 сигналов. Во всех {counts["cash_endpoints_equal_joint"]} книгах этот предел совпал с выданной верхней границей одновременного прохождения кассы и лимита на записанных количествах. Общая включенная область трех книг заканчивается на {annual[0]["joint_year_last_bp"]} б.п. в 2019, {annual[3]["joint_year_last_bp"]} б.п. в 2020 и {annual[6]["joint_year_last_bp"]} б.п. в 2021. Непрерывные границы в таблице относятся к кассе. [Книги и точные отношения](books.csv)

Сигнал с наименьшей допустимой ставкой и первое нарушение при заданной ставке отвечают на разные вопросы. У {peak["model"]} в {peak["year"]} году минимальная кассовая граница {peak_annual["last_bp"]} б.п. приходится на {peak_annual["limiting_signals"]}. При 10 б.п. первое нарушение кассы возникает {peak["first_fail_signal"]}. При 200 б.п. у H и M в 2021 первым становится нарушение лимита {summary["price_obstacle_before_cash"][0]["first_joint_stop_date"]}, а первый дефицит старых резервов по календарю появляется позднее, {summary["price_obstacle_before_cash"][0]["first_fail_signal"]}. [Даты и причины остановки](buffer.csv)

## Разовый запас стартовых денег

Добавка K увеличивает каждый свободный остаток на ту же величину при отсутствии дохода на нее и фиксированных заявках. Одновременно выполнить все ограничения Sₜ(b)+K≥0 можно при K≥max(0, maxₜ(−Sₜ(b))). Меньшая сумма оставляет дефицит в определяющем сигнале. Для непрерывного варианта применяется тот же максимум. Цена округления равна разности двух минимумов по K, каждый определен по всему календарю книги

При 10 б.п. получены следующие величины

{chr(10).join(buffer_table)}

Максимум при этой ставке у {peak["model"]} в {peak["year"]} году составляет {money(peak["buffer_micro"], 6)} USD, или {number(peak["buffer_bp_of_start"], 7)} б.п. стартового капитала. Округление добавки к каждой цене объясняет {money(peak["rounding_buffer_micro"], 6)} USD этого запаса. При 0 и 1 б.п. добавка не нужна ни одной из девяти книг. Для ставок за первым препятствием максимумы описывают статическую чувствительность прежних требований. Подача новых заявок остается STOP. [Минимумы на восьми ставках](buffer.csv)

## Покупки без записи исполнения

Из {counts["unknown_executions"]} заявок без записи исполнения {unknown["orders"]} являются покупками в {unknown["packets"]} пакетах. Их лимитные суммы входят в резерв, а неопределенные количества исполнения и цены остаются UNKNOWN. При ошибочном исключении этих покупок меняются {unknown["changed_discrete_packet_boundaries"]} дискретные и {unknown["changed_continuous_packet_boundaries"]} непрерывные границы партий. Годовые минимумы и разовые запасы на восьми контрольных ставках сохраняются. Резерв по другим сигналам определяет максимальную потребность

На сигнале {witness["signal"]} книги {witness["model"]} удаление {witness["unknown_buy_orders"]} поданных покупок занижает резерв на {money(witness["omitted_reserve_micro"], 6)} USD. Кассовая граница этой партии поднимается с {witness["last_bp"]} б.п. до полного диапазона 0-200 б.п. Годовой предел той же книги остается {witness["joint_book_last_bp"]} б.п. [Строки заявок](omission.csv) [Пакеты с изменением границы](cash.csv)

Сравнение относится к фиксированным архивным количествам и к расчетной доступности кассы. Результат при повторном выборе портфеля, фактическое исполнение и дата перевода средств остаются UNKNOWN
"""


def run(repo, out):
    books, hashes = read_archive(repo)
    cash, buffers, annual, omission = analyze(books)
    summary = summarize(books, hashes, cash, buffers, annual, omission)
    chapter = section(cash, buffers, annual, summary)
    out.mkdir(parents=True, exist_ok=True)
    for name, records in (("cash", cash), ("buffer", buffers), ("books", annual), ("omission", omission)):
        csv_out(out / f"{name}.csv", records)
    (out / "summary.json").write_text(
        json.dumps(summary, default=json_number, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (out / "section.md").write_text(chapter, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py <корень репозитория> <каталог результата>")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
