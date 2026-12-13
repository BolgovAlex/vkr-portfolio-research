"""Первая архивная фаза J2 и отдельная проверка искусственного продолжения."""

from argparse import ArgumentParser
from contextlib import contextmanager
from decimal import localcontext
from functools import partial
from pathlib import Path
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from .. import planning
from .. import run as a2
from ..reproduce import REPO
from . import handoff
from .traversal import COUNTER_VERSION


def synthetic_archive(*, altered=False):
    from ..test_joint import artificial_archive

    return artificial_archive("events", a2.FIRST) if altered else artificial_archive()


@contextmanager
def synthetic_dependencies():
    from ..test_review_a2 import fixed_design, fixed_draws, fixed_risk

    with (
        patch.object(a2.p19.ANNUAL.year, "retry_certified_design", fixed_design),
        patch.object(a2.p19, "verify_draws", fixed_draws),
        patch.object(
            a2.p19.cash_prefix.DEVELOPMENT, "active_independent_assess", fixed_risk
        ),
        patch.multiple(
            a2.p19.cash_prefix,
            FIRST=a2.FIRST,
            SECOND=a2.SECOND,
            END=a2.TERMINAL,
            EXECUTIONS=a2.EXECUTIONS,
        ),
        patch.multiple(a2.GATE, ORIGIN=a2.FIRST, independent_assess=fixed_risk),
    ):
        yield


@contextmanager
def archive_dependencies():
    """Использовать календарь P37 и штатный независимый допуск P19."""
    prefix = a2.p19.cash_prefix
    with (
        patch.multiple(
            prefix,
            FIRST=a2.FIRST,
            SECOND=a2.SECOND,
            END=a2.TERMINAL,
            EXECUTIONS=a2.EXECUTIONS,
        ),
        patch.multiple(
            a2.GATE,
            ORIGIN=a2.FIRST,
            independent_assess=prefix.DEVELOPMENT.active_independent_assess,
        ),
    ):
        yield


@contextmanager
def second_selector(journal=None, limits=None):
    from .selection import select

    def choose(buys, cash, covariance, gated, forced):
        options = {} if limits is None else {"limits": limits}
        result = select(
            buys, cash, covariance, gated, forced, journal=journal, **options
        )
        if result[1].get("counter_version") != COUNTER_VERSION:
            raise ValueError("Второй выбор должен использовать счетчик J2")
        if journal is not None:
            journal.flush()
        return result

    # planning.select вызывается только из Archive.joint во второй заявке
    with patch.object(planning, "select", choose):
        yield


def _keep_partial(path):
    if path.exists():
        path.rename(path.with_name("candidates.partial.jsonl"))


def execute(out, *, reviewed=None, altered=False, limits=None):
    """Проверить передачу искусственной попытки через отдельный процесс A2."""
    return _execute(
        out,
        source=handoff.SYNTHETIC,
        prepare=partial(synthetic_archive, altered=altered),
        reviewed=reviewed,
        limits=limits,
    )


def execute_archive(out):
    """Первая фаза P19, режим 1 base, без интерфейса продолжения."""
    return _execute(out, source=handoff.ARCHIVE, prepare=a2.prepare_archive)


def execute_archive_fixture(out, *, prepare):
    """Тот же архивный путь с искусственным поставщиком и отдельной привязкой."""
    return _execute(out, source=handoff.ARCHIVE_TEST, prepare=prepare)


def check_prefix(view, day):
    marks, events, signals, clocks, releases, quotes, halts, trades, _, _ = view.tape
    expected = {key for key in (a2.FIRST, a2.SECOND) if key <= day}
    if (
        not clocks
        or max(clocks) != day
        or set(signals) != expected
        or set(view.windows) != expected
        or (marks.index.get_level_values("date") > a2.pd.Timestamp(day)).any()
        or any(key > day for series in (events, releases) for key in series)
        or any(key[0] > day for series in (quotes, halts, trades) for key in series)
        or any(key[0] > day for key in view.rights.valuation_only)
    ):
        raise ValueError(f"Хранитель выдал данные вне среза {day}")


def _execute(out, *, source, prepare, reviewed=None, limits=None):
    synthetic = source == handoff.SYNTHETIC
    if not synthetic and (reviewed is not None or limits is not None):
        raise ValueError("Для архива доступна только первая фаза со штатными квотами")
    location = out.resolve()
    if location.is_relative_to(REPO) or any(
        (parent / ".git").exists() for parent in (location, *location.parents)
    ):
        raise ValueError("Квитанции J2 хранятся вне Git")
    out.mkdir(mode=0o700)
    requested, received = [], []
    journal_path = out / handoff.JOURNAL
    try:
        identity = handoff.checked_identity()
        handoff.start_attempt(
            out, identity, "resume" if reviewed else "freeze", source=source
        )
        boundaries = (a2.FIRST, a2.SECOND)
        if reviewed:
            handoff.require_review(*reviewed, identity, source=source)
            boundaries = (*boundaries, a2.TERMINAL)
        with (
            localcontext() as money,
            threadpool_limits(limits=1),
            synthetic_dependencies() if synthetic else archive_dependencies(),
            journal_path.open("xb") as journal,
            second_selector(journal, limits),
            a2.archive_feed(prepare, boundaries=boundaries) as read,
            patch.object(a2, "handoff", handoff),
        ):
            money.prec = 40

            def read_checked(day):
                position = len(requested)
                if position >= len(boundaries) or day != boundaries[position]:
                    raise ValueError(f"Недоступная граница выдачи J2: {day}")
                if day == a2.TERMINAL:
                    if reviewed is None or handoff.code_identity() != identity:
                        raise ValueError(
                            "Продолжение J2 не связано с проверенной попыткой"
                        )
                    expected = handoff.require_review(
                        *reviewed, identity, source=source
                    )
                    handoff.verify_replayed_files(out, expected)
                requested.append(str(day))
                view = read(day)
                if not synthetic:
                    check_prefix(view, day)
                received.append(str(day))
                return view

            result = a2.run_stages(read_checked, out, identity, reviewed=reviewed)
        if result["status"] == handoff.AWAITING_REVIEW:
            if (
                handoff.checked_identity() != identity
                or handoff.binding(out, identity, source=source) != result["handoff"]
                or received != [str(day) for day in boundaries]
            ):
                raise ValueError("Входы или граница изменились перед заморозкой J2")
        elif not synthetic and result["status"] == "complete":
            raise ValueError("Архив J2 должен остановиться после первой фазы")
    except (
        ArithmeticError,
        AssertionError,
        KeyError,
        MemoryError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
    ) as error:
        _keep_partial(journal_path)
        handoff.write_receipt(
            out,
            "error",
            {
                "type": type(error).__name__,
                "detail": str(error),
                "requested_tape": requested,
                "received_tape": received,
                "source": source,
            },
        )
        raise
    if result["status"] not in (handoff.AWAITING_REVIEW, "complete"):
        _keep_partial(journal_path)
    result["requested_tape"] = requested
    result["received_tape"] = received
    result["source"] = source
    handoff.write_receipt(out, "result", result)
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--synthetic", action="store_true")
    mode.add_argument("--archive-freeze", action="store_true")
    parser.add_argument(
        "--out", type=Path, required=True, help="Новый каталог квитанций"
    )
    parser.add_argument("--resume", type=Path, help="Искусственная заморозка J2")
    parser.add_argument(
        "--review-receipt", type=Path, help="Внешняя квитанция пересчета J2"
    )
    args = parser.parse_args()
    if args.archive_freeze and (
        args.resume is not None or args.review_receipt is not None
    ):
        parser.error("Архивная команда J2 выполняет только первую фазу")
    if (args.resume is None) != (args.review_receipt is None):
        parser.error("--resume и --review-receipt используются вместе")
    reviewed = None if args.resume is None else (args.resume, args.review_receipt)
    result = (
        execute_archive(args.out)
        if args.archive_freeze
        else execute(args.out, reviewed=reviewed)
    )
    print(result["status"], handoff.digest(result))
    if result["status"] not in (handoff.AWAITING_REVIEW, "complete"):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
