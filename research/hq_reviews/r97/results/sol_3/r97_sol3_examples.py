"""Короткие журналы для проверки разбора, без проведения решений и сделок"""

from collections import defaultdict


DATES = ("2019-01-02", "2019-01-03", "2019-01-04", "2019-01-07", "2019-01-08")
SIGNALS = {DATES[0]: "2018-12-31", DATES[2]: DATES[1], DATES[4]: DATES[3]}
FIRST = "CUSIP.ZZ0000001"
SECOND = "CUSIP.ZZ0000002"
THIRD = "CUSIP.ZZ0000003"


def claim(security_id, origin, amount_micro, pay_close):
    return {"security_id": security_id, "origin": origin, "amount_micro": amount_micro, "pay_close": pay_close}


def journal(model, claims, dates=DATES):
    accrued, redeemed, daily = defaultdict(int), defaultdict(int), []
    for row in claims:
        accrued[row["origin"]] += row["amount_micro"]
        if row["pay_close"] is not None:
            redeemed[row["pay_close"]] += row["amount_micro"]
    open_amount = 0
    for stamp in dates:
        earned, paid = accrued[stamp], redeemed[stamp]
        open_amount += earned - paid
        daily.append({"date": stamp, "signal": SIGNALS.get(stamp), "earned_micro": earned,
                      "paid_micro": paid, "rights_micro": open_amount})
    return {"year": "2019", "model": model, "synthetic": True,
            "through": dates[-1] if dates else "2018-12-31", "daily": daily,
            "lots": [], "orders": [], "claims": claims}


def examples():
    yield ("EQUAL_SUM_DIFFERENT_COMPOSITION",
           journal("H", [claim(FIRST, DATES[0], 5_000_000, DATES[2]),
                         claim(SECOND, DATES[0], 2_000_000, DATES[2])]),
           journal("H", [claim(FIRST, DATES[0], 2_000_000, DATES[2]),
                         claim(THIRD, DATES[0], 5_000_000, DATES[2])]))
    yield ("ABSENT_RIGHT_AND_KNOWN_ZERO",
           journal("B", [claim(FIRST, DATES[0], 3_000_000, DATES[3]),
                         claim(SECOND, DATES[0], 0, DATES[0])]),
           journal("B", []))
    yield ("PAID_AT_LAST_CLOSE",
           journal("M", [claim(FIRST, DATES[0], 4_000_000, DATES[1])]),
           journal("M", [claim(FIRST, DATES[0], 4_000_000, DATES[4])]))
