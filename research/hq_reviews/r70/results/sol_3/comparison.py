"""Отдельные годовые оценки и сопоставление двух версий 2020"""

from collections import defaultdict
from decimal import Decimal as D

from claims import Close, MODELS, UNKNOWN, require, validate_close


PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
COMMON_END = "2020-12-30"
ARCHIVE_END = "2020-12-31"


def reference_accounts(rows):
    grouped = defaultdict(list)
    for row in rows:
        model = row["model"]
        require(model in MODELS, model)

        def money(name):
            value = row[f"{name}_micro"]
            require(value or name in ("earned", "paid"), (model, row["date"], name))
            return D(value).scaleb(-6) if value else None

        state = Close(row["date"], money("nav"), money("cash"), money("pending"), money("rights"), money("stock"),
                      earned=money("earned"), paid=money("paid"))
        validate_close(state, model)
        grouped[model].append(state)
    require(grouped.keys() == set(MODELS), "R68 model set")
    for model, closes in grouped.items():
        dates = [c.date for c in closes]
        require(len(dates) == 253 and dates == sorted(set(dates)), (model, "R68 calendar"))
        require((dates[0], dates[-1]) == ("2019-12-31", COMMON_END), (model, "R68 endpoints"))
        require(closes[0].earned is None and closes[0].paid is None, (model, "R68 initial flows"))
        for before, after in zip(closes, closes[1:]):
            require(after.earned is not None and after.paid is not None and after.earned >= 0 and after.paid >= 0
                    and before.rights + after.earned - after.paid == after.rights,
                    (model, after.date, "R68 rights identity"))
    return grouped


def sign(value):
    return (value > 0) - (value < 0)


def pair_rows(year, version, endpoints):
    rows = []
    for x, y in PAIRS:
        left, right = endpoints[x], endpoints[y]
        require(left.date == right.date, (year, version, x, y, "pair endpoints"))
        nav_gap = left.nav - right.nav
        rights_gap = left.rights - right.rights
        adjusted = nav_gap - rights_gap
        raw_sign, adjusted_sign = sign(nav_gap), sign(adjusted)
        rows.append(dict(year=year, version=version, date=left.date, pair=f"{x}-{y}",
                         left_nav_usd=left.nav, right_nav_usd=right.nav,
                         left_rights_usd=left.rights, right_rights_usd=right.rights,
                         nav_gap_usd=nav_gap, open_rights_gap_usd=rights_gap,
                         gap_without_end_rights_usd=adjusted, change_from_exclusion_usd=-rights_gap,
                         sign_with_rights=raw_sign, sign_without_rights=adjusted_sign,
                         sign_reversal=raw_sign * adjusted_sign < 0,
                         tie_changed=(raw_sign == 0) != (adjusted_sign == 0)))
    return rows


def compare_2020(archive, reference):
    comparisons, summaries, tails = [], [], []
    for model in MODELS:
        previous, current = archive[2020, model], reference[model]
        require(previous[-1].date == ARCHIVE_END, (model, "R70 archive end"))
        require([c.date for c in previous[:-1]] == [c.date for c in current], (model, "R70/R68 exact dates"))
        matched = []
        for old, new in zip(previous[:-1], current, strict=True):
            difference = old.rights - new.rights
            nav_difference = old.nav - new.nav
            matched.append(dict(model=model, date=old.date, archive_rights_usd=old.rights,
                                r68_rights_usd=new.rights, archive_minus_r68_rights_usd=difference,
                                archive_receivable_count=old.count, r68_model_accruals_usd=new.earned,
                                r68_model_payments_usd=new.paid, archive_cash_usd=old.cash, r68_cash_usd=new.cash,
                                archive_nav_usd=old.nav, r68_nav_usd=new.nav,
                                archive_minus_r68_nav_usd=nav_difference,
                                archive_minus_r68_nav_excluding_rights_usd=nav_difference - difference))
        comparisons.extend(matched)
        key = "archive_minus_r68_rights_usd"
        differs = [r for r in matched if r[key] != 0]
        largest = max(matched, key=lambda r: abs(r[key]))
        a30, a31, r30 = previous[-2], previous[-1], current[-1]
        summaries.append(dict(model=model, first_common=matched[0]["date"], last_common=COMMON_END,
                              matched_dates=len(matched), different_rights_dates=len(differs),
                              equal_rights_dates=len(matched) - len(differs),
                              first_difference=differs[0]["date"] if differs else None,
                              first_difference_usd=differs[0][key] if differs else None,
                              last_difference=differs[-1]["date"] if differs else None,
                              last_difference_usd=differs[-1][key] if differs else None,
                              maximum_abs_difference_date=largest["date"],
                              maximum_abs_difference_usd=abs(largest[key]),
                              archive_rights_end_common_usd=a30.rights, r68_rights_end_common_usd=r30.rights,
                              archive_minus_r68_rights_end_common_usd=a30.rights - r30.rights,
                              archive_minus_r68_nav_end_common_usd=a30.nav - r30.nav,
                              r68_accruals_usd=sum(c.earned for c in current[1:]),
                              r68_payments_usd=sum(c.paid for c in current[1:]),
                              r68_credit_availability_status=UNKNOWN))
        tails.append(dict(model=model, first_date=a30.date, last_date=a31.date,
                          rights_30_usd=a30.rights, rights_31_usd=a31.rights, rights_delta_usd=a31.rights - a30.rights,
                          count_30=a30.count, count_31=a31.count, count_delta=a31.count - a30.count,
                          cash_30_usd=a30.cash, cash_31_usd=a31.cash, cash_delta_usd=a31.cash - a30.cash,
                          pending_30_usd=a30.pending, pending_31_usd=a31.pending,
                          pending_delta_usd=a31.pending - a30.pending,
                          equity_30_usd=a30.equity, equity_31_usd=a31.equity, equity_delta_usd=a31.equity - a30.equity,
                          nav_30_usd=a30.nav, nav_31_usd=a31.nav, nav_delta_usd=a31.nav - a30.nav,
                          r68_2020_12_31_status="OUTSIDE_CALENDAR", actual_payment_status=UNKNOWN))
    return comparisons, summaries, tails
