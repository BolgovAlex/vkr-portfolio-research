"""Функция стартового капитала для двух фиксированных пакетов"""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
CAPITAL = Fraction(100_000)
PRICES = {"ARCHIVE": Fraction(), "LIMIT": Fraction(1)}
PAYOUTS = ("PLAN", "DELAY_ALL")
CAPITAL_FIELDS = (
    "model", "price", "payout", "r1_usd", "r2_usd", "debit1_usd", "available_usd",
    "minimum_usd", "buffer_usd", "binding", "scope",
)


def usd(value: Fraction) -> str:
    remaining = value.denominator
    for prime in (2, 5):
        while remaining % prime == 0:
            remaining //= prime
    if remaining != 1:
        raise ValueError("Сумма USD требует конечной десятичной записи")
    whole, tail = divmod(abs(value.numerator), value.denominator)
    digits = []
    while tail:
        digit, tail = divmod(10 * tail, value.denominator)
        digits.append(str(digit))
    sign = "-" if value < 0 else ""
    return sign + str(whole) + ("." + "".join(digits) if digits else "")


def fraction_fields(prefix, value):
    return {f"{prefix}_num": value.numerator if value is not None else None,
            f"{prefix}_den": value.denominator if value is not None else None}


def describe_curve(context, curve):
    switch = curve.switch()
    shortfall, included = curve.shortfall(CAPITAL)
    if switch is not None:
        switch_status = "AT_ENDPOINT" if switch in (0, 1) else "INTERIOR"
    else:
        switch_status = "TIE_ALL" if curve.binding(0) == "BOTH" else "NONE"
    shortage = "NONE" if shortfall is None else "AT_ARCHIVE" if included else "OPEN_THRESHOLD"
    threshold = dict(
        **context, debit_worsening_usd=usd(curve.slope),
        minimum_increase_usd=usd(curve.minimum(1) - curve.minimum(0)),
        binding_at_archive=curve.binding(0), binding_at_limit=curve.binding(1),
        switch_status=switch_status, **fraction_fields("switch_alpha", switch),
        shortfall_status=shortage, **fraction_fields("shortfall_alpha", shortfall),
        shortfall_lower_included=("YES" if included else "NO") if shortfall is not None else "",
    )
    pieces = [
        dict(**context, **fraction_fields("lower_alpha", piece.left),
             lower_included="YES" if piece.left_included else "NO",
             **fraction_fields("upper_alpha", piece.right), upper_included="YES" if piece.right_included else "NO",
             intercept_usd=usd(piece.intercept), slope_usd=usd(piece.slope), binding=piece.binding)
        for piece in curve.segments()
    ]
    return threshold, pieces


def describe_endpoint(context, alpha, curve, book, timely):
    from research.hq_reviews.r47.results.sol_1.funding import CashEvent, Curve, minimum_capital

    before_close = book.available_before_signal_close if timely else Fraction()
    on_close = book.credit_on_signal_close if timely else Fraction()
    on_execution_close = book.credit_on_second_execution_close if timely else Fraction()
    debit1 = curve.debit(alpha)
    projection = minimum_capital((
        CashEvent("RESERVE", "R1", curve.r1),
        CashEvent("EXECUTE", "R1", debit1),
        CashEvent("RECEIPT", "before_second_signal_close", before_close),
        CashEvent("RECEIPT", "at_second_signal_close", on_close),
        CashEvent("RESERVE", "R2", curve.r2),
        CashEvent("EXECUTE", "R2", book.debit2),
    ))
    minimum = curve.minimum(alpha)
    if projection.minimum != minimum or before_close + on_close != curve.available:
        raise ArithmeticError("Кривая не сходится с хронологическим расчетом")
    buffer = CAPITAL - minimum
    row = dict(
        **context, r1_usd=usd(curve.r1), r2_usd=usd(curve.r2), debit1_usd=usd(debit1),
        available_usd=usd(curve.available), minimum_usd=usd(minimum), buffer_usd=usd(buffer),
        binding=curve.binding(alpha),
    )
    with_sales = Curve(curve.r1, curve.r2, curve.archive_debit, curve.limit_debit, curve.available + book.sale2)
    wrong_minimum = with_sales.minimum(alpha)
    without_closing = CAPITAL - debit1 + before_close
    diagnostics = dict(
        **context, funding_status="FUNDED" if buffer >= 0 else "PRO_FORMA",
        cash_before_second_signal_close_usd=usd(without_closing),
        free_after_r2_excluding_signal_close_credit_usd=usd(without_closing - curve.r2),
        free_after_r2_usd=usd(CAPITAL - debit1 + curve.available - curve.r2),
        signal_close_credit_usd=usd(on_close), next_execution_close_credit_usd=usd(on_execution_close),
        sale2_due_usd=usd(book.sale2), counterfactual_minimum_with_sale2_usd=usd(wrong_minimum),
        counterfactual_understatement_usd=usd(minimum - wrong_minimum),
        max_withdrawal_usd=usd(buffer) if buffer >= 0 else "",
        max_withdrawal_share=usd(buffer / CAPITAL) if buffer >= 0 else "",
    )
    return row, diagnostics


def assemble(raw):
    from research.hq_reviews.r47.results.sol_1.funding import Curve
    from research.hq_reviews.r47.results.sol_1.inputs import FRAMES, MODELS, read_sources, read_window

    window = read_window(raw[FRAMES])
    books = read_sources(raw, window)
    endpoints, thresholds, pieces, diagnostics = [], [], [], []
    for model in MODELS:
        book = books[model]
        for payout in PAYOUTS:
            timely = payout == "PLAN"
            available = book.available if timely else Fraction()
            curve = Curve(book.r1, book.r2, book.debit1, book.r1, available)
            context = dict(model=model, payout=payout, scope=window.scope)
            threshold, segments = describe_curve(context, curve)
            thresholds.append(threshold)
            pieces.extend(segments)
            for price, alpha in PRICES.items():
                endpoint, diagnostic = describe_endpoint(context | {"price": price}, alpha, curve, book, timely)
                endpoints.append(endpoint)
                diagnostics.append(diagnostic)
    receipt = dict(
        scope=window.scope, first_signal=window.signal1, first_execution=window.execution1,
        second_signal=window.signal2, second_execution=window.execution2,
        sessions=len(window.dates), endpoints=len(endpoints), curves=len(thresholds),
        initial_reference_usd=usd(CAPITAL), new_observations=0, policy="STRICT", submission="STOP", trading="STOP",
        transition="STOP", authorization="NOT_GRANTED", event_coverage="UNKNOWN", actual_market_execution="UNKNOWN",
        actual_cash_credit="UNKNOWN", actual_spendable_cash="UNKNOWN", S09_M2="STOP", annual_risk_M="UNKNOWN",
    )
    return endpoints, thresholds, pieces, diagnostics, receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    if root != HERE.parents[4]:
        parser.error("Укажи корень репозитория с этим run.py")
    sys.path.insert(0, str(root))
    from research.hq_reviews.r47.results.sol_1.inputs import BASE, csv_bytes, verified

    endpoints, thresholds, pieces, diagnostics, receipt = assemble(verified(root))
    args.destination.mkdir(parents=True, exist_ok=False)
    for filename, records, fields in (
        ("capital.csv", endpoints, CAPITAL_FIELDS), ("thresholds.csv", thresholds, tuple(thresholds[0])),
        ("curves.csv", pieces, tuple(pieces[0])), ("diagnostics.csv", diagnostics, tuple(diagnostics[0])),
    ):
        (args.destination / filename).write_bytes(csv_bytes(records, fields))
    (args.destination / "receipt.json").write_text(json.dumps(dict(receipt, revision=BASE), sort_keys=True, indent=2) + "\n",
                                                   encoding="utf-8")


if __name__ == "__main__":
    main()
