"""Сверка известных границ и отметок по пяти открытым таблицам R115."""

import argparse
import csv
import json
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

# Прямой запуск с -I исключает каталог сценария из sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import FUND_MARK, UNKNOWN, timeline

CYCLE = Path("research/hq_reviews/r115")
BASE = "26d2e8be7272e1c9227458281e79719c875ef794"
TABLES = ("terms", "dates", "cutoffs", "otc", "funds")
ARCHIVE_END = "2021-12-31"

type Row = dict[str, str]
type Rows = list[Row]
type Evidence = tuple[Rows, Rows, Rows, Rows]


def _read(root, name):
    with (root / CYCLE / "shared" / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def _inputs(root):
    terms, *tables = [_read(root, name) for name in TABLES]
    gap = [row for row in terms if row["series"] == "GAP"]
    keys = {row["event_id"] for row in gap}
    if not gap or len(gap) != len(keys):
        raise ValueError("GAP: пустой набор или повтор события")
    scoped: dict[str, Evidence] = {key: ([], [], [], []) for key in keys}
    for column, records in enumerate(tables):
        for record in records:
            key = record["event_id"]
            if key not in scoped:
                raise ValueError(f"{TABLES[column + 1]}: строка без события GAP")
            scoped[key][column].append(record)
    return gap, scoped


def _attribute(records, field):
    return records[0][field] if records else ""


def _event_interval(row: Row, scoped: Evidence):
    dates, cutoffs, _, _ = scoped
    gap = row["gap"]
    end = _attribute(cutoffs, "gap_end")
    if end and end < gap:
        raise ValueError("конец разрыва до начала")
    for records in (dates, cutoffs):
        source_gap = _attribute(records, "gap_start")
        if source_gap and source_gap != gap:
            raise ValueError("противоречивое начало разрыва")

    at_gap = timeline(row, *scoped, gap)
    known = timeline(row, *scoped, ARCHIVE_END)
    replacement = at_gap["economic_from"] is not None
    if replacement:
        state = "REPLACED_AT_GAP_START"
        needed = "EVIDENCE_OF_HOLDER_ENTITLEMENT_AND_DELIVERY"
    elif row["kind"] == "CONVERSION":
        state = "CONVERSION_CUTOFF_UNRESOLVED_AT_GAP"
        needed = "REGULAR_TRADE_CLOSE_AND_INTRADAY_CUTOFF"
    else:
        state = "VENUE_TRANSITION"
        needed = "LAST_REGULAR_TRADE_AND_OTC_HOLDER_TERMS"

    economic = known["economic_from"]
    replaced_from = gap if replacement else (economic if end and economic and economic <= end else None)
    return {
        "event_id": row["event_id"],
        "issue": row["issue"],
        "kind": row["kind"],
        "effective": row["effective"],
        "event_month": row["effective"][:7],
        "gap_start": gap,
        "gap_month": gap[:7],
        "gap_end": end or UNKNOWN,
        "gap_start_state": state,
        "economic_from_at_gap": at_gap["economic_from"] or UNKNOWN,
        "inactive_from_at_gap": at_gap["inactive_from"] or UNKNOWN,
        "mark_kind_at_gap": at_gap["mark_kind"],
        "economic_from": economic or UNKNOWN,
        "economic_evidence": known["economic_evidence"],
        "inactive_from": known["inactive_from"] or UNKNOWN,
        "inactive_evidence": known["inactive_evidence"],
        "trade_date_in_dates": _attribute(dates, "confirmed_last_trade") or UNKNOWN,
        "exchange_suspension_date_in_cutoffs": _attribute(cutoffs, "exchange_suspension_date") or UNKNOWN,
        "known_replaced_gap_from": replaced_from or UNKNOWN,
        "known_replaced_gap_through": (end or UNKNOWN) if replaced_from else UNKNOWN,
        "primary_closing_trade_on_gap": UNKNOWN,
        "evidence_needed": needed,
    }


def _mark_days(row: Row, scoped: Evidence):
    dates, cutoffs, otc, funds = scoped
    points = {row["effective"], row["gap"]}
    for records, fields in (
        (dates, ("confirmed_last_trade", "first_inactive_regular_session")),
        (cutoffs, (
            "gap_end", "first_inactive_regular_session", "economic_inactive_from_session",
            "last_positive_prc_date", "exchange_suspension_date",
        )),
        (otc, ("date",)),
        (funds, ("as_of_date", "prior_as_of_date")),
    ):
        for record in records:
            points.update(record[field] for field in fields if record[field])

    for day in sorted(points):
        info = timeline(row, *scoped, day)
        yield {
            "event_id": row["event_id"],
            "as_of": day,
            "mark_kind": info["mark_kind"],
            "mark_evidence": "|".join(info["mark_evidence"]) or UNKNOWN,
            "economic_from": info["economic_from"] or UNKNOWN,
            "inactive_from": info["inactive_from"] or UNKNOWN,
            "inactive_evidence": info["inactive_evidence"],
        }


def _otc_rows(row: Row, scoped: Evidence):
    for record in scoped[2]:
        info = timeline(row, *scoped, record["date"])
        yield {
            "event_id": row["event_id"],
            "date": record["date"],
            "dated_ticker": record["dated_ticker"],
            "market": record["market"],
            "mark_kind": info["mark_kind"],
            "source_evidence": record["mark_type"],
            "source_line": record["source_line"],
            "limit": record["limit"],
            "economic_from": info["economic_from"] or UNKNOWN,
            "inactive_from": info["inactive_from"] or UNKNOWN,
        }


def _positive_usd(raw):
    try:
        amount = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError("funds: некорректная оценка USD") from exc
    if not amount.is_finite() or amount <= 0:
        raise ValueError("funds: ожидается положительная оценка USD")
    return Fraction(amount)


def _decimal(value, places):
    with localcontext() as context:
        context.prec = 36
        decimal = Decimal(value.numerator) / Decimal(value.denominator)
        return f"{decimal:.{places}f}"


def _fund_change(row):
    if row["currency"] != "USD":
        raise ValueError("funds: ожидается USD")
    current = _positive_usd(row["unit_price"])
    previous = _positive_usd(row["prior_unit_price"])
    difference = current - previous
    change_pct = 100 * difference / previous
    return {
        "event_id": row["event_id"],
        "fund": row["fund"],
        "prior_as_of_date": row["prior_as_of_date"],
        "as_of_date": row["as_of_date"],
        "prior_usd_per_share": row["prior_unit_price"],
        "current_usd_per_share": row["unit_price"],
        "change_usd_per_share": _decimal(difference, 2),
        "change_usd_per_share_exact": str(difference),
        "change_pct": _decimal(change_pct, 6),
        "change_pct_exact": str(change_pct),
        "mark_kind": FUND_MARK,
        "source_line": row["source_line"],
    }


def build(root):
    terms, scoped = _inputs(root)
    tables = {"intervals": [], "marks": [], "otc_transitions": [], "cbe_fund_changes": []}
    fund_keys = set()
    for row in terms:
        evidence = scoped[row["event_id"]]
        tables["intervals"].append(_event_interval(row, evidence))
        tables["marks"].extend(_mark_days(row, evidence))
        tables["otc_transitions"].extend(_otc_rows(row, evidence))
        for fund_row in evidence[3]:
            key = (fund_row["event_id"], fund_row["fund"], fund_row["as_of_date"], fund_row["prior_as_of_date"])
            if key in fund_keys:
                raise ValueError("funds: повтор датированной пары фонда")
            fund_keys.add(key)
            tables["cbe_fund_changes"].append(_fund_change(fund_row))
    return tables


def summarize(root, tables):
    intervals = tables["intervals"]
    funds = tables["cbe_fund_changes"]
    otc = tables["otc_transitions"]
    return {
        "base_sha": BASE,
        "input_manifest": (CYCLE / "sol_4.sha256").as_posix(),
        "input_manifest_sha256": sha256((root / CYCLE / "sol_4.sha256").read_bytes()).hexdigest(),
        "series": "GAP",
        "events": len(intervals),
        "gap_start_states": dict(Counter(row["gap_start_state"] for row in intervals)),
        "economic_boundary_known": sum(row["economic_from"] != UNKNOWN for row in intervals),
        "regular_inactive_boundary_known": sum(row["inactive_from"] != UNKNOWN for row in intervals),
        "regular_inactive_by_gap_start": sum(row["inactive_from_at_gap"] != UNKNOWN for row in intervals),
        "different_event_and_gap_month": [
            row["issue"] for row in intervals if row["event_month"] != row["gap_month"]
        ],
        "otc_evidence_rows": len(otc),
        "otc_evidence_types": dict(Counter(row["source_evidence"] for row in otc)),
        "cbe_fund_pairs": len(funds),
        "cbe_change_usd_per_share_exact": sorted({row["change_usd_per_share_exact"] for row in funds}),
        "cbe_change_pct_exact": sorted({row["change_pct_exact"] for row in funds}),
        "new_primary_closing_trades_proved": 0,
        "historical_publication_time": UNKNOWN,
        "actual_holder_entitlement_delivery_and_execution": UNKNOWN,
        "wide_market_run": "STOP",
    }


def render_section(summary, tables):
    states = summary["gap_start_states"]
    funds = tables["cbe_fund_changes"]
    fund_names = ", ".join(row["fund"] for row in funds)
    percentage = funds[0]["change_pct"].replace(".", ",")
    difference = funds[0]["change_usd_per_share"].replace(".", ",")
    prior = _decimal(Fraction(funds[0]["prior_usd_per_share"]), 2).replace(".", ",")
    current = _decimal(Fraction(funds[0]["current_usd_per_share"]), 2).replace(".", ",")
    lines = [
        "# Что остается от старой бумаги при пропуске цены в США",
        "",
        f"Из {summary['events']} датированных случаев в {states['REPLACED_AT_GAP_START']} "
        "к началу первого пропуска старая бумага уже преобразована в право на деньги или акции преемника. "
        f"У {states['CONVERSION_CUTOFF_UNRESOLVED_AT_GAP']} конверсий в сам день пропуска точная граница внутри сессии UNKNOWN. "
        f"Еще {states['VENUE_TRANSITION']} случая относятся к обращению на другой площадке. "
        f"Первая полностью неактивная регулярная сессия установлена в {summary['regular_inactive_boundary_known']} случаях, "
        f"в {summary['regular_inactive_by_gap_start']} из них она уже наступила к началу разрыва",
        "",
        "Экономическая дата в таблице показывает сессию, к которой замена уже установлена. Для COC-B и CBE "
        "это первая подтвержденная неактивная регулярная сессия после датированной конверсии. "
        "UNKNOWN на границе оставляет открытым вопрос о всей регулярной сессии. "
        "Последняя дата в исходном поле торгов указывает на датированное свидетельство. "
        "Для MIR есть более поздняя сделка в день остановки. "
        "Пустая исходная граница конца разрыва остается UNKNOWN",
        "",
        "| Выпуск | Дата события | Документированные границы разрыва | Экономическая граница | Первая полностью неактивная сессия |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in tables["intervals"]:
        values = (
            row["issue"], row["effective"], f"{row['gap_start']} / {row['gap_end']}",
            row["economic_from"], row["inactive_from"],
        )
        lines.append("| " + " | ".join(values) + " |")
    lines.extend([
        "",
        "AGC и HET остаются открытыми на 29.08.2001 и 28.01.2008 соответственно. "
        "У AGC подтвержден день конверсии, у HET дополнительно известен день остановки и сохранена просьба эмитента "
        "прекратить торги к концу сессии. Час остановки, полный торговый статус и первичная цена этих закрытий UNKNOWN. "
        "Экономическая граница наступает с 30.08.2001 и 29.01.2008 соответственно. "
        "У RATL и CMX завершение до открытия позволяет установить обе границы на дату события",
        "",
        "COC-B завершил обращение 30.08.2002. Первая неактивная сессия и первый пропуск относятся к 03.09.2002. "
        "Август содержит событие, сентябрь содержит пропуск старой бумаги после преобразования. "
        "У SGP это состояние подтверждено на обеих границах разрыва 04.11 и 05.11.2009. "
        "В учете замена прекращает отдельную оценку старой позиции с установленной границы "
        "при подтвержденном остатке и применимости условий. Дата поставки и доступность денег требуют отдельных сведений",
        "",
        "## Что подтверждают переходы OTC",
        "",
        "- MIR 15.07.2003 имеет сделку NYSE до остановки. Для заявленной первой неактивной сессии есть "
        "свидетельство торговли в тот же день, поэтому полностью неактивная регулярная сессия UNKNOWN. "
        "MIRKQ перешел на Pink Sheets 16.07, первое OTC-закрытие UNKNOWN. Квартальный диапазон заявок относится к другому горизонту",
        "- WAMUQ имеет подтвержденное обычное закрытие NYSE 25.09.2008 и остановку при открытии 26.09. "
        "Приостановка датирована 29.09, на эту же дату вторичные источники дают OTC Close 0,034 USD. "
        "Доступное исполнение и статус делистинга остаются UNKNOWN",
        "- MTLQQ на 02.06.2009 относится к старой бумаге GM с тогдашним обозначением GMGMQ. "
        "Отметка 0,610 USD в 16:47 классифицируется как OTC-котировка. "
        "Заключительная сделка и доход держателя UNKNOWN. Доказательств конверсии в акции нового GM в этом событии нет",
        "",
        "## Оценки CBE и дата их применения",
        "",
        f"В {summary['cbe_fund_pairs']} фондах ({fund_names}) оценка одной акции снизилась с {prior} USD "
        f"на 29.11.2012 до {current} USD на 30.11.2012. Изменение в каждом фонде составило {difference} USD "
        f"на акцию и {percentage}% от оценки 29 ноября. Числитель один и тот же, знаменатель {prior} USD, "
        "наблюдения относятся к одной бумаге. Это разница оценок фондов. "
        "Точный момент преобразования и первичная цена регулярного закрытия 30 ноября остаются UNKNOWN. "
        "Экономическая граница и первая полностью неактивная регулярная сессия датированы 03.12.2012",
        "",
        "Функция показывает только наступившие календарные границы и сведения о выбранном дне. "
        "Значение за 29 ноября используется в разности по паре, записанной с датой оценки 30 ноября. "
        "При запросе 29 ноября эта строка еще не дает отметку. Исторический момент публикации версии UNKNOWN. "
        "Результат относится к 13 датированным случаям. Для первичной цены нужны датированные сведения площадки "
        "о сделке закрытия, для статуса обращения нужны свидетельства о часе и характере остановки, "
        "для учета прав держателя нужны данные об остатке на границе права и история поставки. "
        "Расчет счета широкого рынка STOP",
        "",
        "[Интервалы](intervals.csv), [отметки по дням](marks.csv), [переходы OTC](otc_transitions.csv), [оценки CBE](cbe_fund_changes.csv)",
    ])
    return "\n".join(lines) + "\n"


def run(root, out):
    tables = build(root)
    summary = summarize(root, tables)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(render_section(summary, tables), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run(args.root, args.out)
