"""Офлайн-проверка очереди выбытий на 300 закрытиях США"""

import argparse
import csv
import json
import sys
from collections import Counter
from decimal import Decimal
from fractions import Fraction
from itertools import groupby
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))

import tape

from api import CLAIM_FIELDS, DELTA_FIELDS, UNKNOWN, fraction_field, iso_day, transitions


FIRST = "1996-12-31"
LAST = "2021-11-30"
FOCUS = ("AGC-200108", "CBE-201211", "HET-200801", "MIR-201012", "TWX-200101")


def compact_state(ticker, state):
    event = state["event"]
    claim = {field: event.get(field) for field in CLAIM_FIELDS}
    known = sum(value not in (None, UNKNOWN) for value in claim.values())
    if not known:
        terms_status = UNKNOWN
    else:
        terms_status = "KNOWN" if known == len(claim) else "PARTIAL"
    return dict(
        ticker=ticker, last_seen=state["last_seen"], exit_day=state["exit_day"],
        event_day=event["day"], kind=event["kind"], state=event["state"],
        successor=event["successor"] or None, terms_status=terms_status,
        **claim, **{field: event.get(field) for field in DELTA_FIELDS},
    )


def phase_rows(block, previous_day, history, events):
    """Проверяет внутренние даты, не используя состав конца их месяца"""
    closing = block["day"]
    rows = sorted(block["rows"], key=lambda row: (row["day"], row["ticker"]))
    result = []
    for event_day, group in groupby(rows, key=lambda row: row["day"]):
        if event_day > closing or (previous_day is not None and event_day <= previous_day):
            raise ValueError(f"events: WRONG_MONTH_BLOCK {event_day}/{closing}")
        current = list(group)
        events.extend(current)
        close_prefix = history if event_day == closing else {
            day: members for day, members in history.items() if day <= event_day
        }
        asof = transitions(event_day, close_prefix, events)
        for event in current:
            result.append(dict(block_close=closing, asof=event_day,
                               **compact_state(event["ticker"], asof[event["ticker"]])))
    return result


def audit(shared, through=LAST):
    """Подает каждому вызову только его даты и уже раскрытые записи"""
    iso_day(through, "through")
    if through > LAST:
        raise ValueError(f"through: OUTSIDE_R124_SIGNALS {through}")
    days = [row["day"] for row in tape.read(shared / "dates.csv") if row["day"] <= through]
    history, events = {}, []
    closes, changes, phases = [], [], []
    previous_day, previous, current = None, {}, {}
    samples = tape.months(days, shared)
    event_blocks = tape.blocks("events", days, shared)
    for (day, rows, _), block in zip(samples, event_blocks, strict=True):
        if block["day"] != day or (previous_day is not None and day <= previous_day):
            raise ValueError(f"calendar: MISORDERED_BLOCK {day}")
        tickers = {row["ticker"] for row in rows}
        if len(tickers) != len(rows):
            raise ValueError(f"roster_history: DUPLICATE_TICKER_DAY {day}")
        history[day] = tickers
        in_month = phase_rows(block, previous_day, history, events)
        phases.extend(in_month)
        previous_day = day
        if day < FIRST:
            continue

        current = transitions(day, history, events)
        changed = [ticker for ticker, state in current.items() if previous.get(ticker) != state]
        for ticker in changed:
            changes.append(dict(asof=day, **compact_state(ticker, current[ticker])))
        closes.append(dict(
            asof=day, roster_keys=len(tickers), new_event_rows=len(in_month), changed_keys=len(changed),
            event_keys=len(current), visible_exit_keys=sum(row["exit_day"] is not None
                                                            for row in current.values()),
            pending=sum(row["event"]["state"] == "PENDING" for row in current.values()),
        ))
        previous = current

    return dict(closes=closes, changes=changes, phases=phases, states=current,
                warmup_months=sum(day < FIRST for day in days))


def premature_credit(row):
    """Цена подмены условного права доступным имуществом на старую акцию"""
    def amount(field):
        return fraction_field(row[field], f"{row['ticker']}/{field}")

    cash = amount("cash_claim") + amount("special_claim")
    shares = amount("whole_claim") + amount("fraction_claim")
    liquid_delta = amount("free_cash_delta")
    stock_delta = amount("successor_available_delta")
    return dict(
        ticker=row["ticker"], asof=row["asof"], successor=row["successor"],
        known_cash_claim_usd=str(cash), nominal_successor_shares=str(shares),
        source_cash_available_delta_usd=str(liquid_delta), source_successor_available_delta_shares=str(stock_delta),
        premature_cash_overstatement_usd=str(cash - liquid_delta),
        premature_available_shares_overstatement=str(shares - stock_delta),
        actual_settlement=UNKNOWN,
    )


def summarize(report):
    closes, phases, changes = (report[key] for key in ("closes", "phases", "changes"))
    states = [compact_state(ticker, row) for ticker, row in report["states"].items()]
    focus = {
        ticker: dict(
            event_dates=[row for row in phases if row["ticker"] == ticker],
            signal_dates=[row for row in changes if row["ticker"] == ticker],
        )
        for ticker in FOCUS
    }
    cbe = next(row for row in focus["CBE-201211"]["event_dates"] if row["state"] == "REPLACED")
    return dict(
        scope="US_S03_ARCHIVE_RETROSPECTIVE",
        first_signal=closes[0]["asof"], last_signal=closes[-1]["asof"], signals=len(closes),
        warmup_months=report["warmup_months"], event_rows=len(phases), event_tickers=len(states),
        event_kinds=dict(sorted(Counter(row["kind"] for row in phases).items())),
        latest_states=dict(sorted(Counter(row["state"] for row in states).items())),
        latest_term_status=dict(sorted(Counter(row["terms_status"] for row in states).items())),
        event_tickers_with_exit=closes[-1]["visible_exit_keys"], monthly_change_rows=len(changes),
        venue_without_monetary_terms=[row["ticker"] for row in states if row["kind"] == "VENUE"],
        partly_known_conversions=[row["ticker"] for row in states if row["terms_status"] == "PARTIAL"],
        premature_credit_example=premature_credit(cbe), focus=focus,
        access_on_historical_date=UNKNOWN, actual_position_or_settlement=UNKNOWN,
        account_and_selection="STOP", market_runs="STOP",
    )


def write_table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: UNKNOWN if value is None else value for key, value in row.items()}
                         for row in rows)


def ru_day(value):
    if value is None:
        return UNKNOWN
    year, month, day = value.split("-")
    return f"{day}.{month}.{year}"


def decimal(text):
    number = Fraction(text)
    value = format(Decimal(number.numerator) / Decimal(number.denominator), "f")
    return value.replace(".", ",")


def section(result):
    focus = result["focus"]
    twx, mir = (focus[name]["signal_dates"][0] for name in ("TWX-200101", "MIR-201012"))
    cbe_start, cbe_end = focus["CBE-201211"]["signal_dates"]
    premature = result["premature_credit_example"]
    transitions_table = "\n".join(
        f"| {ticker} | {ru_day(info['event_dates'][0]['event_day'])} | "
        f"{ru_day(info['event_dates'][1]['event_day'])} | "
        f"{ru_day(info['signal_dates'][-1]['asof'])} | {term} |"
        for ticker, term in (
            ("AGC-200108", "0,579 акции AIG"),
            ("HET-200801", "90 USD"),
            ("CBE-201211", "39,15 USD и 0,77479 акции ETN"),
        )
        for info in (focus[ticker],)
    )
    return f"""# Условия выбытия на старую акцию на историческом календаре

На {result['signals']} исторических закрытиях S03 от {ru_day(result['first_signal'])} до {ru_day(result['last_signal'])} программа получила {result['event_rows']} датированных состояний для {result['event_tickers']} выбывших меток. К концу окна выявлены точные связи с последним присутствием и первым следующим отсутствием для {result['event_tickers_with_exit']} меток. Последние состояния дают {result['latest_term_status']['KNOWN']} полных и {result['latest_term_status']['PARTIAL']} частичный набор условий конверсии, еще у {result['latest_term_status'][UNKNOWN]} меток известна только запись о площадке. У CMX-200703 в последнем состоянии остаются отдельно известные 7,50 USD специального требования, право на 1 целую акцию CVS и дробное право на 0,67 акции, а основной денежный компонент остается UNKNOWN

TWX-200101 последний раз присутствовала {ru_day(twx['last_seen'])}, первое отсутствие видно {ru_day(twx['exit_day'])}. Состояние от {ru_day(twx['event_day'])} описывает право на 1 целую акцию и долю в 0,5 акции TWX-201806 на одну старую акцию. Прирост доступного количества акций преемника по этой записи равен нулю. Для MIR-201012 первое отсутствие видно {ru_day(mir['exit_day'])}, а запись от {ru_day(mir['event_day'])} сообщает о площадке. Сумма права, выплата и поставка для MIR остаются UNKNOWN

| Метка | Состояние PENDING | Дата известных условий | Первое закрытие с известными условиями | Номинал на одну старую акцию |
| --- | --- | --- | --- | --- |
{transitions_table}

CBE-201211 на {ru_day(cbe_start['asof'])} еще входит в состав, а сумма права UNKNOWN. На 03.12.2012 видны условия конверсии, последним доступным срезом состава остается ноябрьский. На {ru_day(cbe_end['asof'])} впервые видно отсутствие метки в составе. Признавать выбытие в ноябрьском срезе означало бы использовать следующее наблюдение

Подстановка номинала CBE в доступное имущество 03.12.2012 завысила бы свободную кассу на {decimal(premature['premature_cash_overstatement_usd'])} USD и доступные акции ETN на {decimal(premature['premature_available_shares_overstatement'])} на одну старую акцию. В записи изменения кассы и доступного количества равны нулю. Последующий расчет по дробной части и факт получения имущества на счет остаются UNKNOWN

Сверка относится к составу S03 и датированному ретроспективному справочнику. Более поздние блоки не подаются расчету на раннюю дату. Историческая доступность версии свидетельства, наличие позиции владельца и прекращение обязательств UNKNOWN. Справочник прав не участвует в кассе, ценах, рангах и отборе. Допуск новых сделок STOP
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    report = audit(args.repo / "research/hq_reviews/r124/shared")
    result = summarize(report)
    args.out.mkdir(parents=True, exist_ok=True)
    for name in ("closes", "changes", "phases"):
        write_table(args.out / f"{name}.csv", report[name])
    (args.out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
    )
    (args.out / "section.md").write_text(section(result), encoding="utf-8")


if __name__ == "__main__":
    main()
