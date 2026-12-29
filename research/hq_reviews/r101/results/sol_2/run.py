"""Календарь наблюдений и отдельный контроль непрерывности TEST"""

import csv
from decimal import Decimal
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from calendar_inputs import HORIZONS, add_month, decision_view, diagnostics, span
from ledger import USD, Claim, State, Step, advance, cash_only_replay, export_state, initial, instructions, replay


BASE = "2ec9bf49070d267c1ad6178c09c402a0d7a87e31"


def window_account(rows, years):
    start = initial(rows[0]["month"])
    months = [row["return_month"] for row in rows]
    state, entries = replay(start, instructions(months))
    wrong = cash_only_replay(start, instructions(months))
    if len(entries) != 12*years or any(row["status"] != "OK" for row in [*entries, *wrong]):
        raise AssertionError("Учебный счет не прошел предписанное окно")
    yearly = []
    for row, flawed in zip(entries, wrong, strict=True):
        if not row["month"].endswith("-12"):
            continue
        lost = flawed["dropped_sales_micro"] + flawed["dropped_rights_micro"]
        if row["nav_micro"] - flawed["nav_micro"] != lost:
            raise AssertionError("Разница переноса не сходится с потерянными требованиями")
        yearly.append(dict(
            years=years, year=row["month"][:4], through=row["month"], symbol="TEST",
            cash_micro=row["cash_micro"], sales_micro=row["sales_micro"], rights_micro=row["rights_micro"],
            stocks_micro=row["stocks_micro"], nav_micro=row["nav_micro"],
            cash_only_nav_micro=flawed["nav_micro"], lost_nav_micro=lost,
            dropped_sales_micro=flawed["dropped_sales_micro"], dropped_rights_micro=flawed["dropped_rights_micro"],
            early_sale_cash_micro=row["early_sale_cash_micro"], early_sale_overstatement_micro=row["sales_micro"],
        ))
    return [dict(years=years, **row) for row in entries], yearly, export_state(state)


def window_counts(rows, years, final):
    stats = {
        "signals": span(rows, lambda row: row["s03_keys"] is not None),
        "paths16": span(rows, lambda row: row["paths16"] == "YES"),
        "paths200": span(rows, lambda row: row["paths200"] == "YES"),
    }
    out = dict(years=years, required=12*years, first_month=rows[0]["month"], last_month=rows[-1]["month"],
               market_status="UNKNOWN", **{k: v["count"] for k, v in stats.items()},
               synthetic_months=len(rows), synthetic_end_micro=final["nav_micro"],
               next_snapshot_months=sum(r["next_snapshot_status"] == "KNOWN" for r in rows),
               market_months_executed_r101=0, training_ready_status="UNKNOWN",
               only_1990s_summary_months=sum(row["raw_scope"] == "DOCUMENTED_AGGREGATE_ONLY" for row in rows),
               prior_to_documented_input_months=sum(row["raw_scope"] == "UNKNOWN" for row in rows),
               )
    for metric, stat in stats.items():
        out.update({f"{metric}_{field}": value for field, value in stat.items() if field != "count"})
    return out


def checks(signals):
    # The selector consumes date keys only for rows outside the requested snapshot.
    cutoff = "2016-02-29"
    original = decision_view(signals, cutoff)
    without = decision_view((r for r in signals if r["signal_date"] <= cutoff), cutoff)
    changed = decision_view((r if r["signal_date"] <= cutoff else {"signal_date": r["signal_date"]}
                            for r in signals), cutoff)
    clock = [add_month("1972-01", i) for i in range(600)]
    start = initial("1971-12")
    stable_end, stable = replay(start, instructions(clock), limit=300)
    cut_end, cut = replay(start, instructions(clock[:300]))
    altered = [*instructions(clock[:300]), Step(clock[300], None, None)]
    changed_end, altered_rows = replay(start, altered, limit=300)
    if not (original and original == without == changed and stable_end == cut_end == changed_end
            and stable == cut == altered_rows):
        raise AssertionError("Будущие поля повлияли на префикс")

    state = State("2019-06", 0, 100, 1000)
    _, sale = advance(state, Step("2019-07", 1000, 1000, buy=1, sell=40, sale_due="2019-08"))
    pending = State("2019-06", 10*USD, 100, 1000, (Claim("SALE", 400*USD, "2019-06", None),))
    _, missed_term = advance(pending, Step("2019-07", 1000, 1000, buy=2, right_micro_per_share=250_000,
                                          right_due="2019-08"))
    due = State("2019-06", 0, 100, 1000, (Claim("SALE", 400*USD, "2019-06", "2019-07"),))
    _, missed_price = advance(due, Step("2019-07", None, None, sell=40, sale_due="2019-08",
                                       right_micro_per_share=250_000, right_due="2019-08"))
    if (sale["buy_status"] != "INSUFFICIENT_CASH" or sale["sold"] != 40
            or missed_term["buy_status"] != "CASH_UNKNOWN" or missed_term["earned_micro"] != 25*USD
            or missed_price["sell_status"] != "PRICE_UNKNOWN" or missed_price["sale_paid_micro"] != 400*USD):
        raise AssertionError("Нарушена независимость фаз")
    return dict(
        future=dict(status="PASS", signal_date=cutoff, dated_keys=len(original), synthetic_prefix_months=len(stable)),
        same_month_sale=sale, missing_due=missed_term, missing_price=missed_price,
    )


def money(amount):
    return f"{Decimal(amount)/USD:,.2f}".replace(",", " ").replace(".", ",")


def section(windows, years, terminal, last_decision, path_totals, observed):
    small, large = windows[0], windows[-1]
    end = next(row for row in years if row["years"] == 50 and row["through"] == "2021-12")
    coverage = "\n".join(f"| {r['years']} | {r['required']} | {r['signals']} | {r['only_1990s_summary_months']} | "
                         f"{r['prior_to_documented_input_months']} | {r['paths16']} | {r['paths200']} | "
                         f"{money(r['synthetic_end_micro'])} |" for r in windows)
    complete_paths = f"{path_totals['complete']:,}".replace(",", " ")
    return f"""### Проверка горизонта данных и непрерывности счета

Для управления с января 1997 по декабрь 2021 года нужны {small['required']} решений от декабрьского сигнала 1996 года до ноябрьского сигнала 2021 года. Для 50 лет нужны {large['required']} решений. Месяцы из описанной архивной сводки 1990-х дают только ориентир по сырью. Датированный состав и общая готовность рыночных входов на этих месяцах остаются UNKNOWN. Знаменатель реестра всего широкого рынка США отсутствует, поэтому доля в раскрытой когорте не измеряет покрытие рынка

| Лет | Нужно решений | Есть ключи S03 | Только сводка 1990-х | Раньше документированных слоев | S04 от 16 | S04 от 200 | Конечный NAV TEST, USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{coverage}

На оси решений ключи S03 есть в {small['signals']} месяцах с {small['signals_first']} по {small['signals_last']}. Число полных календарных лет по месяцам управления с января по декабрь составляет {small['signals_full_years']}. От 16 условно полных путей S04 без карантина наблюдается {small['paths16']} месяцев подряд с {small['paths16_first']} по {small['paths16_last']}, включая {small['paths16_full_years']} полных лет. Порог 200 проходит в {small['paths200']} месяцах, самый длинный участок {small['paths200_longest']} месяцев с {small['paths200_first']} по {small['paths200_last']}, полных лет {small['paths200_full_years']}. При равной длине учитывается раннее начало. Среди {complete_paths} путей с исходным флагом полноты и без карантина у {path_totals['complete_entry_gap']} остается отдельный пробел по событию на входе. Совпадение или расхождение ключей в следующем снимке используется только для проверки покрытия. Это диагностика покрытия, ее значения не входят в отбор бумаг или проверку готовности оптимизатора

Последний сигнал {last_decision['signal_date']} имеет {last_decision['s03_keys']} ключей S03. У {last_decision['s04_censored']} ключей S04 начало в декабре, следующее исполнение после предела окна и исход полного пути цензурирован. На {terminal['evaluation_date']} наблюдается снимок S03 с {terminal['s03_keys']} ключами. Эта дата задает конец годовой оценки, состояние реального счета после декабрьской оценки остается UNKNOWN. У отдельного декабрьского среза S04 {terminal['s04_censored']} цензурированных ключей и отсутствует вход следующего января. Новый январский сигнал за правым краем не добавляется

Для TEST сумма $V_t=C_t+A_t+R_t+q_tP_t$ объединяет расчетную кассу, продажи к расчету, права и оценку остатка. При постоянной цене изменение NAV равно новым правам минус комиссия. В июле право начисляется на 100 акций, в декабре на 60. За год начисляется 40,00 USD, комиссии на покупку и две продажи составляют 0,60 USD. Погашение продажи или права меняет распределение денег, сумма счета сохраняется

В 50-летнем TEST после {large['synthetic_months']} переходов конечный NAV составляет {money(end['nav_micro'])} USD. Касса составляет {money(end['cash_micro'])} USD, в продажах к расчету остаются {money(end['sales_micro'])} USD, в правах {money(end['rights_micro'])} USD. Срок обеих сумм приходится на январь за границей опыта. Перенос одной кассы через 49 границ теряет {money(end['lost_nav_micro'])} USD, его конечная оценка {money(end['cash_only_nav_micro'])} USD. Зачисление декабрьской продажи в день сделки завышает кассу на {money(end['early_sale_overstatement_micro'])} USD при том же NAV. При досрочном признании также права завышение составило бы {money(end['sales_micro']+end['rights_micro'])} USD

Изъятие будущих строк и удаление их признаков сохраняет {observed['future']['dated_keys']} ключей на {observed['future']['signal_date']}, все {observed['future']['synthetic_prefix_months']} шагов префикса TEST сохраняются при удалении или изменении следующих инструкций. Пустой срок сохраняет требование и оставляет неподтвержденное поступление вне кассы. Пустая цена останавливает зависимую сделку и оценку открытых акций, известное погашение и начисление проходят. Продажа сегодня оставляет выручку в расчетах и не покрывает сегодняшнюю покупку

На R101 выполнены только учебные переходы TEST. В плане отдельно зафиксирован прежний период разработки до 30.12.2020 на ограниченной группе. Реальная длина непрерывного рыночного счета для широкого состава и независимо подтвержденная длительность остаются UNKNOWN. Предыстория обучения, широкий датированный реестр и допуск к рынку остаются необходимыми для длинного опыта

[Окна](windows.csv), [диагностика по месяцам](months.csv), [учебный счет](ledger.csv), [годовые остатки и контрпробы](yearly.csv)
"""


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root, output):
    _, months, raw_signals, terminal = diagnostics(root)
    windows, all_ledger, all_years, terminal_accounts = [], [], [], {}
    for h in HORIZONS:
        part = [r for r in months if r[f"y{h}"] == "1"]
        entries, yearly, account = window_account(part, h)
        all_ledger.extend(entries)
        all_years.extend(yearly)
        windows.append(window_counts(part, h, yearly[-1]))
        terminal_accounts[str(h)] = account
    probes = checks(raw_signals)
    path_totals = {name: sum(row[f"s04_{name}"] for row in months if row[f"s04_{name}"] is not None)
                   for name in ("complete", "complete_entry_gap", "censored", "quarantine")}
    output.mkdir(parents=True)
    write_csv(output / "months.csv", months)
    write_csv(output / "windows.csv", windows)
    write_csv(output / "ledger.csv", all_ledger)
    write_csv(output / "yearly.csv", all_years)
    summary = dict(base_sha=BASE, role="sol_2", windows=windows, path_totals=path_totals,
                   terminal_evaluation=terminal, last_decision=months[-1], terminal_test_accounts=terminal_accounts,
                   probes=probes, market={"status": "STOP", "reason": "Допущен только учебный TEST"},
                   continuous_market_history={"status": "UNKNOWN"},
                   independently_verified_market_years={"status": "UNKNOWN"},
                   broad_market_coverage={"status": "UNKNOWN"})
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                         encoding="utf-8")
    (output / "section.md").write_text(section(windows, all_years, terminal, months[-1], path_totals, probes),
                                      encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование - run.py КОРЕНЬ НОВЫЙ_ВЫХОД")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
