"""Денежный пример по принятым архивным сводкам и партиям"""

from fractions import Fraction
from pathlib import Path

from evidence import BP, FEE, HQ, ZERO, EvidenceIssue, exact, indexed, integer, key_row, numeric, records, require, verdict

ANNUAL = HQ / "r94/acceptance/output/annual.csv"
CHARGES = HQ / "r95/acceptance/output/charges.csv"
COMPARISON = HQ / "r95/acceptance/output/comparison.csv"
FUNDING = HQ / "r95/results/sol_4/output/funding.csv"
PACKETS = HQ / "r95/results/sol_4/output/packets.csv"
WINDOWS = {(year, model) for year in ("2019", "2020", "2021") for model in ("H", "B", "M")}
ARCHIVE_KEYS = ("year", "model")
YEAR = "2020"
POLICY = "B"
RATE = "10"
BASE_RATE = "3"


def coverage(annual) -> dict:
    if WINDOWS - annual.keys():
        raise EvidenceIssue("UNKNOWN", "Неполное покрытие годовых книг")
    require(annual.keys() == WINDOWS, "Лишние годовые книги")
    orders, missing = 0, 0
    for row in annual.values():
        n, gap = integer(row, "orders"), integer(row, "missing")
        require(0 <= gap <= n, "Противоречие счетчиков подач")
        orders += n
        missing += gap
    return {
        "period": "2019-2021", **verdict(), "submitted": orders, "recorded": orders - missing,
        "missing": missing, "reason_of_missing_execution": "UNKNOWN", "actual_execution": "UNKNOWN",
        "source_keys": f"{ANNUAL}: year/model, orders/missing, все девять годовых книг",
    }


def annual_example(root: Path, annual) -> dict:
    charge = indexed(records(root, CHARGES), ("year", "model", "fee_bp"))
    benchmark = indexed(records(root, COMPARISON), ("year", "pair"))
    bm = key_row(benchmark, (YEAR, "B-M"))
    settled = {}
    delta_rate = Fraction(int(RATE) - int(BASE_RATE), BP)
    for model, suffix in (("B", "left"), ("M", "right")):
        old = key_row(annual, (YEAR, model))
        source_old = key_row(charge, (YEAR, model, BASE_RATE))
        source_new = key_row(charge, (YEAR, model, RATE))
        volume, end = numeric(old, "volume_usd"), numeric(old, "last_usd")
        missing = integer(old, "missing")
        require(missing == integer(bm, f"missing_{suffix}"), "Счетчики пропусков пары расходятся")
        require(numeric(old, "return_pct") == (end / 100_000 - 1) * 100, "Не совпадает стартовый капитал")
        require(numeric(source_old, "end_usd") == end, "При 3 б.п. конечные оценки расходятся")
        corrected = end - delta_rate * volume
        require(corrected == numeric(source_new, "end_usd"), "При 10 б.п. конечная поправка расходится")
        settled[model] = (volume, end, corrected, missing)
    b_vol, b_old, b_new, b_missing = settled["B"]
    m_vol, m_old, m_new, m_missing = settled["M"]
    return {
        "year": YEAR, "pair": "B-M", **verdict(), "start_each_usd_exact": "100000",
        "commission_before_bp": int(BASE_RATE), "commission_after_bp": int(RATE),
        "extra_bp": int(RATE) - int(BASE_RATE), "extra_pct_exact": exact(100 * delta_rate),
        "b_recorded_nominal_usd_exact": exact(b_vol), "m_recorded_nominal_usd_exact": exact(m_vol),
        "b_minus_m_nominal_usd_exact": exact(b_vol - m_vol),
        "gap_at_3_usd_exact": exact(b_old - m_old), "gap_at_10_usd_exact": exact(b_new - m_new),
        "gap_reduction_usd_exact": exact(delta_rate * (b_vol - m_vol)), "b_missing": b_missing, "m_missing": m_missing,
        "source_keys": f"{ANNUAL}: {YEAR}/B|M; {CHARGES}: {YEAR}/B|M/3|10; {COMPARISON}: {YEAR}/B-M",
    }


def _snapshot(row, prior_gross: Fraction, prior_fees: Fraction) -> dict:
    rate_bp = integer(row, "rate_bp")
    rate = Fraction(rate_bp, BP)
    require(numeric(row, "prior_gross_usd_exact") == prior_gross and numeric(row, "prior_archived_fee_usd_exact") == prior_fees,
            "Накопленные номинал или комиссия не совпадают с предшествующими партиями")
    cash = numeric(row, "signal_cash_usd_exact")
    limits = numeric(row, "purchase_limits_usd_exact")
    require(limits >= 0 and prior_gross >= 0 and prior_fees == FEE * prior_gross, "Непригодная база денежного расчета")
    correction = prior_fees - rate * prior_gross
    adjusted = cash + correction
    reserve = limits * (1 + rate)
    margin = adjusted - reserve
    for field, value in (("signal_correction", correction), ("adjusted_signal_cash", adjusted), ("reserve", reserve),
                         ("margin", margin), ("margin_slope", prior_gross + limits)):
        require(numeric(row, f"{field}_usd_exact") == value, f"Сумма сигнала расходится: {field}")
    expected = "DEFICIT" if margin < 0 else "COVERED"
    require(row.get("cash_check") == expected and row.get("spendability") == "UNKNOWN", "Статус денег расходится")
    return {
        "year": YEAR, "model": POLICY, **verdict(), "rate_bp": rate_bp, "signal": row["signal"], "execution": row["execution"],
        "arithmetic_result": expected, "spendability": "UNKNOWN",
        "signal_cash_usd_exact": exact(cash),
        "prior_recorded_nominal_usd_exact": exact(prior_gross), "prior_archived_fee_usd_exact": exact(prior_fees),
        "signal_extra_fee_usd_exact": exact(-correction), "adjusted_cash_usd_exact": exact(adjusted),
        "purchase_limits_usd_exact": exact(limits), "reserve_usd_exact": exact(reserve), "margin_usd_exact": exact(margin),
        "deficit_usd_exact": exact(-margin) if margin < 0 else "0",
        "reserve_extra_over_3_usd_exact": exact((rate - FEE) * limits),
        "margin_reduction_from_3_usd_exact": exact((rate - FEE) * (prior_gross + limits)),
        "margin_reduction_per_bp_usd_exact": exact((prior_gross + limits) / BP),
        "source_keys": f"{PACKETS}: {YEAR}/{POLICY}/{row['month']}/{rate_bp}",
    }


def _first_deficit(packets, accepted: dict, rate: str, selected_signal: str | None = None) -> dict:
    """Сверка записей до нужного сигнала с накоплением только расходов"""

    prior_gross, prior_fees = ZERO, ZERO
    previous_execution = ""
    chosen, first = None, None
    for month in range(1, 13):
        row = key_row(packets, (YEAR, POLICY, str(month), rate))
        require(previous_execution <= row["signal"] < row["execution"], "Нарушена последовательность сигнала и партии")
        point = _snapshot(row, prior_gross, prior_fees)
        if selected_signal == point["signal"]:
            chosen = point
        if point["arithmetic_result"] == "DEFICIT":
            first = point
            break
        # Для следующего сигнала используем суммы этой записанной партии
        flow = row.get("flow_status")
        if flow != "OK":
            raise EvidenceIssue("STOP" if flow == "STOP" else "UNKNOWN", "Суммы предыдущей партии не допущены")
        nominal = numeric(row, "recorded_gross_usd_exact")
        fee = numeric(row, "archived_total_fee_usd_exact")
        require(nominal >= 0 and fee == FEE * nominal, "Номинал и прежняя комиссия партии расходятся")
        prior_gross += nominal
        prior_fees += fee
        previous_execution = row["execution"]
    require(accepted.get("spendability") == "UNKNOWN", "Расходуемость не подтверждена источником")
    if first is not None:
        require(accepted["arithmetic_result"] == "DEFICIT" and first["signal"] == accepted["first_known_deficit_signal"]
                and first["execution"] == accepted["first_known_deficit_execution"],
                "Дата первого дефицита расходится")
        require(numeric(accepted, "first_deficit_usd_exact") == -Fraction(first["margin_usd_exact"]), "Сумма первого дефицита расходится")
        return first
    require(accepted["arithmetic_result"] == "ALL_COVERED", "Базовая последовательность имеет другой итог")
    if chosen is None:
        raise EvidenceIssue("UNKNOWN", "Не найден сопоставимый сигнал базовой ставки")
    return chosen


def reservation(root: Path) -> list[dict]:
    packets = indexed((r for r in records(root, PACKETS) if r.get("year") == YEAR and r.get("model") == POLICY
                       and r.get("rate_bp") in {BASE_RATE, RATE}), ("year", "model", "month", "rate_bp"))
    funding = indexed(records(root, FUNDING), ("year", "model", "rate_bp"))
    high = _first_deficit(packets, key_row(funding, (YEAR, POLICY, RATE)), RATE)
    try:
        low = _first_deficit(packets, key_row(funding, (YEAR, POLICY, BASE_RATE)), BASE_RATE, high["signal"])
        for field in ("signal", "execution", "signal_cash_usd_exact", "prior_recorded_nominal_usd_exact",
                      "prior_archived_fee_usd_exact", "purchase_limits_usd_exact"):
            require(low[field] == high[field], f"Сменился вход сигнала при смене ставки: {field}")
    except EvidenceIssue as issue:
        low = {"year": YEAR, "model": POLICY, "rate_bp": int(BASE_RATE), **verdict(issue)}
    return [low, high]


def calculate(root: Path) -> dict[str, list[dict]]:
    try:
        annual = indexed(records(root, ANNUAL), ARCHIVE_KEYS)
    except EvidenceIssue as issue:
        summary = {"period": "2019-2021", **verdict(issue)}
        year = {"year": YEAR, "pair": "B-M", **verdict(issue)}
    else:
        try:
            summary = coverage(annual)
        except EvidenceIssue as issue:
            summary = {"period": "2019-2021", **verdict(issue)}
        try:
            year = annual_example(root, annual)
        except EvidenceIssue as issue:
            year = {"year": YEAR, "pair": "B-M", **verdict(issue)}
    try:
        cash = reservation(root)
    except EvidenceIssue as issue:
        cash = [{"year": YEAR, "model": POLICY, "rate_bp": int(rate), **verdict(issue)}
                for rate in (BASE_RATE, RATE)]
    return {"archive_coverage": [summary], "archive_comparison": [year], "reserve_example": cash}
