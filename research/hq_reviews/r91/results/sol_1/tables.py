"""Контракт экрана и подробные таблицы состава"""

from collections import Counter
from fractions import Fraction

from composition import Edges, Move, Run, Study, edges, longest_run, moves
from inputs import MODELS, Start, Window


SCREEN_FIELDS = ("year", "window", "start", "end", "pair", "left_positions", "right_positions", "common", "union", "jaccard_pct")
DISPLAY = 1_000_000_000
MOVE_NAMES = ("ENTRY", "EXIT", "RETAINED_INCREASE", "RETAINED_DECREASE", "RETAINED_UNCHANGED")


def exact(value: Fraction | None) -> str:
    return "" if value is None else str(value)


def decimal(value: Fraction | int | None) -> str:
    if value is None:
        return ""
    ticks = round(Fraction(value) * DISPLAY)
    whole, rest = divmod(abs(ticks), DISPLAY)
    return f"{'-' if ticks < 0 else ''}{whole}.{rest:09d}"


def percent(value: Fraction | None) -> str:
    return decimal(100 * value if value is not None else None)


def codes(names) -> str:
    return "|".join(sorted(names))


def window_key(start: Start, window: Window) -> tuple[str, str, str, str]:
    return start.year, window.name, start.closes[window.start].date, start.closes[window.end].date


def screen(studies: list[Study]):
    for study in studies:
        for window in study.start.all_windows():
            for history in study.pairs:
                close = history.daily[window.end]
                yield (*window_key(study.start, window), history.pair, len(close.left), len(close.right),
                       len(close.common), len(close.union), percent(close.result))


def boundary_counts(studies: list[Study]):
    for study in studies:
        start = study.start
        for boundary, i in enumerate(start.boundaries):
            close = start.closes[i]
            for model, book in zip(MODELS, close.books, strict=True):
                yield (start.year, boundary, close.date, model, len(book.post), book.archive_count, book.registry_count,
                       int(book.has_fills), "OK")


def boundary_positions(studies: list[Study]):
    for study in studies:
        start = study.start
        for boundary, i in enumerate(start.boundaries):
            close = start.closes[i]
            for model, book in zip(MODELS, close.books, strict=True):
                for sid, quantity in sorted(book.post.items()):
                    yield (start.year, boundary, close.date, model, sid, book.pre.get(sid, 0), quantity)


def end_movements(start: Start, window: Window, index: int) -> tuple[Move, ...]:
    before = start.closes[window.start].books[index].post
    after = start.closes[window.end].books[index].post
    return moves(before, after)


def position_changes(studies: list[Study]):
    for study in studies:
        start = study.start
        for window in start.windows:
            for i, model in enumerate(MODELS):
                for move in end_movements(start, window, i):
                    yield (*window_key(start, window), model, move.security_id, move.before, move.after,
                           move.after - move.before, move.kind)


def window_changes(studies: list[Study]):
    for study in studies:
        start = study.start
        for window in start.windows:
            for i, model in enumerate(MODELS):
                before, after = (len(start.closes[t].books[i].post) for t in (window.start, window.end))
                counts = Counter(move.kind for move in end_movements(start, window, i))
                kept = counts["RETAINED_INCREASE"] + counts["RETAINED_DECREASE"] + counts["RETAINED_UNCHANGED"]
                frames = [close.books[i] for close in start.closes[window.start + 1:window.end + 1]]
                yield (*window_key(start, window), model, before, after, kept, *(counts[k] for k in MOVE_NAMES),
                       int(before == after and counts["ENTRY"] > 0),
                       sum(book.pre != book.post for book in frames),
                       sum(book.pre.keys() != book.post.keys() for book in frames), sum(book.has_fills for book in frames))


def daily_overlap(studies: list[Study]):
    for study in studies:
        start = study.start
        head_end, tail_start = start.windows[0].end, start.windows[-1].start
        for i, close in enumerate(start.closes):
            part = "INITIAL" if i == 0 else "OPENING" if i <= head_end else "CORE" if i <= tail_start else "CLOSING"
            for pair in study.pairs:
                value = pair.daily[i]
                ratio = value.result
                yield (start.year, close.date, pair.pair, part, len(value.left), len(value.right),
                       len(value.common), len(value.union), exact(ratio), percent(ratio),
                       codes(value.common), codes(value.left - value.right), codes(value.right - value.left),
                       "OK" if ratio is not None else "UNKNOWN", "" if ratio is not None else "EMPTY_UNION")


def run_fields(start: Start, run: Run | None):
    if run is None:
        return 0, "", ""
    return run.closes, start.closes[run.start].date, start.closes[run.end].date


def window_overlap(studies: list[Study]):
    for study in studies:
        for i, window in enumerate(study.start.all_windows()):
            for history in study.pairs:
                _, stats = history.windows[i]
                ratio = stats.average
                fixed = history.daily[stats.fixed_run.start].left if stats.fixed_run else frozenset()
                yield (*window_key(study.start, window), history.pair, stats.closing_count, stats.known,
                       stats.closing_count - stats.known, stats.equal, stats.unequal, exact(ratio), percent(ratio),
                       *run_fields(study.start, stats.equal_run), *run_fields(study.start, stats.fixed_run), codes(fixed),
                       "OK" if ratio is not None else "UNKNOWN", "" if ratio is not None else "EMPTY_UNION")


def book_runs(studies: list[Study]):
    for study in studies:
        start = study.start
        for window in start.all_windows()[:2]:
            for i, model in enumerate(MODELS):
                sets = [frozenset(day.books[i].post) for day in start.closes[window.start + 1:window.end + 1]]
                run = longest_run(sets, window.start + 1, fixed=True)
                chosen = codes(start.closes[run.start].books[i].post) if run is not None else ""
                yield (*window_key(start, window), model, *run_fields(start, run), chosen)


def edge_values(result: Edges) -> tuple[Fraction | None, ...]:
    return (result.total.average, result.core.average, result.head.average, result.tail.average,
            result.gap, result.head_effect, result.tail_effect, result.head_level, result.core_level, result.tail_level)


def edge_rows(studies: list[Study]):
    for study in studies:
        for history in study.pairs:
            row = edges(study.start, history)
            numbers = edge_values(row)
            yield (study.start.year, history.pair, row.total.known, row.core.known, row.head.known, row.tail.known,
                   row.head.unequal, row.tail.unequal, *(percent(value) for value in numbers),
                   *(exact(value) for value in numbers), *(codes(x) for x in (*row.head_persistent, *row.tail_persistent)),
                   "OK" if row.gap is not None else "UNKNOWN", "" if row.gap is not None else "EMPTY_UNION")


def all_tables(studies: list[Study]):
    core = ("year", "window", "start", "end")
    boundary = ("year", "boundary", "date", "model")
    edge_metrics = ("year_mean", "core_mean", "opening_mean", "closing_mean", "year_minus_core",
                    "opening_shift", "closing_shift", "opening_contribution", "core_contribution", "closing_contribution")
    return (
        ("screen", SCREEN_FIELDS, screen(studies)),
        ("boundary_counts", (*boundary, "post_positions", "r70_position_count", "r79_positions", "r79_has_fills",
                             "status"), boundary_counts(studies)),
        ("boundary_positions", (*boundary, "security_id", "pre_quantity", "post_quantity"), boundary_positions(studies)),
        ("position_changes", (*core, "model", "security_id", "start_post", "end_post", "delta_shares", "kind"),
         position_changes(studies)),
        ("window_changes", (*core, "model", "start_positions", "end_positions", "retained", "entries", "exits",
                            "retained_increase", "retained_decrease", "retained_unchanged", "same_count_changed_names",
                            "closes_with_qty_change", "closes_with_name_change", "closes_with_fill_flag"),
         window_changes(studies)),
        ("overlap_daily", ("year", "date", "pair", "phase", "left_positions", "right_positions", "common", "union",
                           "jaccard_exact", "jaccard_pct", "common_names", "left_only", "right_only", "status", "reason"),
         daily_overlap(studies)),
        ("overlap_windows", (*core, "pair", "closes", "known_closes", "unknown_closes", "identical_closes",
                             "different_closes", "mean_jaccard_exact", "mean_jaccard_pct", "equal_run_closes",
                             "equal_run_first", "equal_run_last", "fixed_run_closes", "fixed_run_first", "fixed_run_last",
                             "fixed_run_names", "status", "reason"), window_overlap(studies)),
        ("unchanged_book_runs", (*core, "model", "run_closes", "run_first", "run_last", "run_names"), book_runs(studies)),
        ("edge_contributions", ("year", "pair", "year_known", "core_known", "opening_known", "closing_known",
                                "opening_mismatch_closes", "closing_mismatch_closes",
                                *(f"{name}_{'pp' if i >= 4 else 'pct'}" for i, name in enumerate(edge_metrics)),
                                *(f"{name}_ratio_exact" for name in edge_metrics),
                                "head_into_core_left_only", "head_into_core_right_only", "core_into_tail_left_only",
                                "core_into_tail_right_only", "status", "reason"),
         edge_rows(studies)),
    )
