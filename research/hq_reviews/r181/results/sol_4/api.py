"""Пересечение условий целого входа по одним и тем же сигналам"""

from decimal import Decimal

from r181 import feed


_CONDITIONS = ("priced", "no_zero", "transfer")
_FIELDS = ("priced", "no_zero", "whole", "transfer", "passed")
_BLOCKERS = ("missing", "zero", "transfer_unknown", "censored")


def _lot_flags(lots):
    if lots is None:
        return None
    priced = lots["targets"] > 0 and lots["missing"] == 0
    no_zero = lots["zero"] == 0
    whole = priced and no_zero
    transfer = (
        lots["positive"] > 0 and lots["positive"] == lots["transferred"]
        and lots["common_session"] is not None
    )
    passed = whole and transfer
    feed.require(
        (priced, whole, transfer, passed)
        == tuple(lots[k] for k in ("priced_all", "all_whole", "transfer_all", "all_three")),
        "Счетчики и признаки целого входа",
    )
    return dict(priced=priced, no_zero=no_zero, whole=whole, transfer=transfer, passed=passed)


def _entry(r, books):
    flags = [_lot_flags(r["after"][book]["lots"]) for book in books]
    if any(item is None for item in flags):
        return dict(covered=False, **dict.fromkeys(_FIELDS))
    return dict(covered=True, **{key: all(item[key] for item in flags) for key in _FIELDS})


def entry(r, g):
    """Проверить все книги группы на одной дате после сигнала"""
    feed.require(g in feed.GROUPS, "Группа сравнения")
    return _entry(r, g)


def _profile(rows, days, denominator):
    return dict(
        feed.profile(rows, days), dates=sorted(days),
        share_pct=f"{Decimal(100 * len(days)) / denominator:.2f}" if denominator else None,
    )


def _nearest(covered, candidates, books):
    if not candidates:
        return None

    def zeros(row):
        return sum(row["after"][b]["lots"]["zero"] for b in books)

    row = min(
        (r for r in covered if r["day"] in candidates),
        key=lambda r: (zeros(r), r["day"]),
    )
    return dict(
        day=row["day"], end=row["end"], zero_targets=zeros(row),
        books={
            b: {key: row["after"][b]["lots"][key] for key in ("targets", "positive", "zero")}
            for b in books
        },
    )


def _summary(rows, entries, books):
    flags = entries[books]
    covered = [r for r in rows if flags[r["day"]]["covered"]]
    denominator = len(covered)

    def select(keys):
        return {r["day"] for r in covered if all(flags[r["day"]][k] for k in keys)}

    def profile(days):
        return _profile(rows, days, denominator)

    stages = {"covered": select(())}
    stages.update((key, select((key,))) for key in ("priced", "whole", "passed"))
    conditions = {key: select((key,)) for key in ("no_zero", "transfer")}
    lost = {
        key: sorted(stages[previous] - stages[key])
        for previous, key in zip(("covered", "priced", "whole"), ("priced", "whole", "passed"), strict=True)
    }
    strict_in = {
        r["day"] for r in covered if all(r["signal"]["books"][b]["prior"] == "STRICT" for b in books)
    }
    strict_out = {
        r["day"] for r in covered if all(r["after"][b]["phase"] == "STRICT" for b in books)
    }
    without = {}
    for key in _CONDITIONS:
        days = select(tuple(k for k in _CONDITIONS if k != key))
        without[key] = dict(
            **profile(days), added_dates=sorted(days - stages["passed"]),
            strict_in=len(days & strict_in), strict_out=len(days & strict_out),
        )

    blockers = {}
    for key in _BLOCKERS:
        totals = {r["day"]: sum(r["after"][b]["lots"][key] for b in books) for r in covered}
        days = {day for day, n in totals.items() if n}
        blockers[key] = dict(count=len(days), dates=sorted(days), targets=sum(totals.values()))

    successful_books = {}
    for r in covered:
        day = r["day"]
        passed = [b for b in books if entries[b][day]["passed"]]
        if passed:
            successful_books[day] = passed

    closest = _nearest(covered, select(("priced", "transfer")) - stages["passed"], books)
    return dict(
        denominator_signals=denominator,
        stages={key: profile(days) for key, days in stages.items()},
        independent={key: profile(days) for key, days in conditions.items()},
        sequential_lost_dates=lost, blockers=blockers, without=without,
        phase=dict(
            strict_in={key: len(days & strict_in) for key, days in stages.items()},
            strict_out={key: len(days & strict_out) for key, days in stages.items()},
            first_dependent_dates=sorted(strict_in - strict_out),
            strict_in_passed_dates=sorted(stages["passed"] & strict_in),
            strict_out_passed_dates=sorted(stages["passed"] & strict_out),
        ),
        union_passed=profile(set(successful_books)), successful_books=successful_books,
        nearest_miss=closest, nearest_miss_reason=None if closest else "NO_MISS_WITH_PRICES_AND_TRANSFER",
    )


def study():
    """Получить профили отдельных книг, HBM и HBME на полном календаре"""
    rows = feed.cases()
    units = (*feed.BOOKS, *feed.GROUPS)
    results = {g: {r["day"]: _entry(r, g) for r in rows} for g in units}
    groups = {g: _summary(rows, results, g) for g in feed.GROUPS}
    books = {b: _summary(rows, results, b) for b in feed.BOOKS}
    covered = [(r, b) for r in rows for b in feed.BOOKS if results[b][r["day"]]["covered"]]
    return dict(
        calendar_signals=len(rows), nominal_signals=sum(r["nominal"] for r in rows),
        nominal_slices=len(covered),
        passing_slices=sum(results[b][r["day"]]["passed"] for r, b in covered),
        prior_flat_slices=sum(r["signal"]["books"][b]["prior"] == "FLAT" for r, b in covered),
        books=books, groups=groups,
        lost_when_adding_e={
            key: [
                day for day, flags in results["HBM"].items()
                if flags[key] and not results["HBME"][day][key]
            ]
            for key in _FIELDS
        },
    )
