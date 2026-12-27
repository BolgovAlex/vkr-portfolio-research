"""Оборот по знаменателям, парные разности и сверка версий"""

from dataclasses import replace
from fractions import Fraction as F
from typing import Any

from books import ARCHIVE, CLASSES, COMMON_END, CURRENT, MODELS, YEARS, Book, require


PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
CAP_PP = 25
BASES = ("initial", "mean_with_start", "mean_without_start", "pre_proxy", "pre_proved")


def mean(values):
    return sum(values, F(0)) / len(values)


def turnover(book: Book):
    navs = list(book.days.values())
    mean_with_start = mean(navs)
    mean_without_start = mean(navs[1:])
    batch_rows = []
    for batch in book.batches:
        proved = batch.proven_pre_nav
        row = dict(
            version=book.version, year=book.year, model=book.model, end=next(reversed(book.days)),
            signal=batch.signal, execution=batch.execution, buy_usd=batch.buy, sell_usd=batch.sell,
            gross_usd=batch.gross, fees_usd=batch.fees, nav_after_usd=batch.nav_close,
            nav_initial_usd=navs[0], mean_with_start_usd=mean_with_start, mean_without_start_usd=mean_without_start,
            pre_proxy_usd=batch.conditional_pre_nav, pre_proved_usd=proved,
            strict_status="OK" if proved is not None else "UNKNOWN", pre_nav_evidence=batch.proof,
            initial_ratio=batch.gross / navs[0], mean_with_start_ratio=batch.gross / mean_with_start,
            mean_without_start_ratio=batch.gross / mean_without_start,
            pre_proxy_ratio=batch.gross / batch.conditional_pre_nav,
            pre_proved_ratio=batch.gross / proved if proved is not None else None,
            **batch.checks,
            **{f"{name}_usd": dollars for name, dollars in batch.classes.items()},
            **{f"{name}_pre_ratio": dollars / batch.conditional_pre_nav for name, dollars in batch.classes.items()},
        )
        batch_rows.append(row)
    return batch_rows


def sum_known(rows, key):
    values = [row[key] for row in rows]
    return None if any(v is None for v in values) else sum(values, F(0))


def annual_book(book: Book, rows):
    summary: dict[str, Any] = dict(
        version=book.version, year=book.year, model=book.model, source_status=book.source_status,
        start=next(iter(book.days)), end=next(reversed(book.days)), marks=len(book.days), batches=len(rows),
        nav_initial_usd=rows[0]["nav_initial_usd"], mean_with_start_usd=rows[0]["mean_with_start_usd"],
        mean_without_start_usd=rows[0]["mean_without_start_usd"], archived_reported_ratio=book.reported_turnover,
        proved_batches=sum(row["strict_status"] == "OK" for row in rows),
        **{key: sum_known(rows, key) for key in ("buy_usd", "sell_usd", "gross_usd", "fees_usd",
            "submitted_lines", "filled_lines", "no_fill_rows")},
        **{f"{base}_ratio": sum_known(rows, f"{base}_ratio") for base in BASES},
        **{f"{name}_usd": sum_known(rows, f"{name}_usd") for name in CLASSES},
        **{f"{name}_pre_ratio": sum_known(rows, f"{name}_pre_ratio") for name in CLASSES},
    )
    ratio_full = summary["mean_with_start_ratio"]
    ratio_subset = summary["mean_without_start_ratio"]
    for name in CLASSES:
        summary[f"{name}_fraction_of_gross"] = summary[f"{name}_usd"] / summary["gross_usd"] if summary["gross_usd"] else None
    summary["strict_s01_status"] = "OK" if summary["pre_proved_ratio"] is not None else "UNKNOWN"
    if book.reported_turnover is not None:
        require(ratio_full is not None and ratio_subset is not None, f"{book.year}/{book.model}", "нет оборота", "UNKNOWN")
        # Архивное отношение опубликовано с 12 десятичными знаками
        residual_full = ratio_full - book.reported_turnover
        residual_subset = ratio_subset - book.reported_turnover
        summary.update(
            residual_with_start=residual_full, residual_without_start=residual_subset,
            archived_with_start="MATCH" if F(format(ratio_full, ".12f")) == book.reported_turnover else "DIFFERS",
            archived_without_start="MATCH" if F(format(ratio_subset, ".12f")) == book.reported_turnover else "DIFFERS",
        )
        require(summary["archived_with_start"] == "MATCH", f"{book.year}/{book.model}", "не воспроизводится архивная норма")
    return summary


def aligned(a: Book, b: Book):
    key = f"{a.version}/{a.year}/{a.model}-{b.model}"
    require(list(a.days) == list(b.days), key, "дневные календари различаются", "UNKNOWN")
    require([(r.signal, r.execution) for r in a.batches] == [(r.signal, r.execution) for r in b.batches],
            key, "сетки партий различаются", "UNKNOWN")


def compare_ratio(left, right):
    return None if left is None or right is None else 100 * (left - right)


def status(gap):
    return "UNKNOWN" if gap is None else "PASS" if gap <= CAP_PP else "FAIL"


def pair_row(left, right) -> dict[str, Any]:
    gaps = {f"{base}_gap_pp": compare_ratio(left[f"{base}_ratio"], right[f"{base}_ratio"]) for base in BASES}
    classes = {
        **{f"{name}_gap_usd": left[f"{name}_usd"] - right[f"{name}_usd"] for name in CLASSES},
        **{f"{name}_pre_proxy_gap_pp": compare_ratio(left[f"{name}_pre_ratio"], right[f"{name}_pre_ratio"]) for name in CLASSES},
    }
    return dict(pair=f'{left["model"]}-{right["model"]}', version=left["version"], year=left["year"], end=left["end"],
                gross_gap_usd=left["gross_usd"] - right["gross_usd"], **gaps, **classes)


def pair_tables(books, rows, summaries):
    indexed = {(b.version, b.year, b.model): b for b in books}
    batches, annual = [], []
    windows = [(ARCHIVE, year) for year in YEARS] + [(CURRENT, "2020")]
    for version, year in windows:
        for left, right in PAIRS:
            left_key, right_key = (version, year, left), (version, year, right)
            aligned(indexed[left_key], indexed[right_key])
            summary = pair_row(summaries[left_key], summaries[right_key])
            checks = {f"{base}_check": status(summary[f"{base}_gap_pp"]) for base in BASES}
            annual.append(dict(**summary, allowance_pp=CAP_PP,
                               strict_s01_margin_pp=CAP_PP - summary["pre_proved_gap_pp"] if summary["pre_proved_gap_pp"] is not None else None,
                               **checks))
            ytd = F(0)
            for a, b in zip(rows[left_key], rows[right_key], strict=True):
                detail = pair_row(a, b)
                ytd += detail["pre_proxy_gap_pp"]
                batches.append(dict(**detail, signal=a["signal"], execution=a["execution"], pre_proxy_gap_ytd_pp=ytd))
    return annual, batches


def compare_2020(archive, current):
    require(archive.year == current.year == "2020" and archive.model == current.model, "versions/2020", "книги разных лет или политик")
    common = replace(archive, days={day: nav for day, nav in archive.days.items() if day <= COMMON_END},
                     batches=tuple(b for b in archive.batches if b.execution <= COMMON_END), reported_turnover=None)
    aligned(common, current)
    old_full_rows, old_rows, new_rows = (turnover(book) for book in (archive, common, current))
    old_full_mean = sum_known(old_full_rows, "mean_with_start_ratio")
    old_common_mean = sum_known(old_rows, "mean_with_start_ratio")
    old_pre = sum_known(old_rows, "pre_proxy_ratio")
    new_mean = sum_known(new_rows, "mean_with_start_ratio")
    new_pre = sum_known(new_rows, "pre_proved_ratio")
    detail = []
    for old, new in zip(old_rows, new_rows, strict=True):
        require(new["pre_proved_usd"] is not None, f"versions/2020/{new['signal']}", "нет подтвержденного знаменателя R68", "UNKNOWN")
        gross_delta = new["gross_usd"] - old["gross_usd"]
        volume = 100 * gross_delta / old["pre_proxy_usd"]
        nav = 100 * new["gross_usd"] * (1 / new["pre_proved_usd"] - 1 / old["pre_proxy_usd"])
        total = compare_ratio(new["pre_proved_ratio"], old["pre_proxy_ratio"])
        require(volume + nav == total, f"versions/2020/{new['signal']}", "не сходится разность версий")
        detail.append(dict(
            model=archive.model, signal=new["signal"], execution=new["execution"],
            archive_gross_usd=old["gross_usd"], r68_gross_usd=new["gross_usd"], gross_delta_usd=gross_delta,
            archive_conditional_pre_usd=old["pre_proxy_usd"], r68_proved_pre_usd=new["pre_proved_usd"],
            version_gap_pp=total, nominal_effect_pp=volume, nav_effect_pp=nav,
        ))
    first, end = next(iter(common.days)), next(reversed(common.days))
    summary = dict(
        model=archive.model, common_start=first, common_end=end, common_marks=len(common.days),
        archive_full_end=next(reversed(archive.days)), archive_s01_status="UNKNOWN", current_s01_status="OK",
        first_nav_old_usd=common.days[first], first_nav_r68_usd=current.days[first],
        first_nav_gap_usd=current.days[first] - common.days[first],
        last_nav_old_usd=common.days[end], last_nav_r68_usd=current.days[end],
        last_nav_gap_usd=current.days[end] - common.days[end],
        archive_gross_common_usd=sum(r["gross_usd"] for r in old_rows),
        r68_gross_common_usd=sum(r["gross_usd"] for r in new_rows),
        gross_delta_usd=sum(r["gross_delta_usd"] for r in detail),
        archive_full_mean_ratio=old_full_mean, archive_common_mean_ratio=old_common_mean, r68_common_mean_ratio=new_mean,
        archive_common_pre_proxy_ratio=old_pre, r68_common_pre_proved_ratio=new_pre,
        archive_calendar_effect_pp=compare_ratio(old_common_mean, old_full_mean),
        archive_definition_effect_pp=compare_ratio(old_pre, old_common_mean),
        common_version_effect_pp=compare_ratio(new_pre, old_pre),
        same_mean_version_effect_pp=compare_ratio(new_mean, old_common_mean),
        nominal_effect_pp=sum(r["nominal_effect_pp"] for r in detail), nav_effect_pp=sum(r["nav_effect_pp"] for r in detail),
        total_effect_to_r68_s01_pp=compare_ratio(new_pre, old_full_mean),
    )
    return summary, detail


def tables(all_books, order_comparison):
    rows = {(b.version, b.year, b.model): turnover(b) for b in all_books}
    summaries = {(b.version, b.year, b.model): annual_book(b, rows[b.version, b.year, b.model]) for b in all_books}
    pair, pair_batches = pair_tables(all_books, rows, summaries)
    versions, version_batches = {}, []
    for model in MODELS:
        archived = next(b for b in all_books if (b.version, b.year, b.model) == (ARCHIVE, "2020", model))
        current = next(b for b in all_books if (b.version, b.model) == (CURRENT, model))
        versions[model], detail = compare_2020(archived, current)
        version_batches.extend(detail)
    version_pairs = [
        dict(pair=f"{left}-{right}", **{
            field: versions[left][field] - versions[right][field] for field in (
                "first_nav_gap_usd", "last_nav_gap_usd", "gross_delta_usd", "archive_calendar_effect_pp",
                "archive_definition_effect_pp", "common_version_effect_pp", "same_mean_version_effect_pp",
                "nominal_effect_pp", "nav_effect_pp", "total_effect_to_r68_s01_pp",
            )
        }) for left, right in PAIRS
    ]
    return dict(
        turnover=[row for book_rows in rows.values() for row in book_rows],
        annual=list(summaries.values()), pairs=pair, pair_batches=pair_batches,
        orders=order_comparison, versions=list(versions.values()), version_batches=version_batches, version_pairs=version_pairs,
    )
