"""Заморозка и возобновление J2 на искусственной ленте C2."""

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
from ..test_joint import artificial_archive
from ..test_review_a2 import fixed_design, fixed_draws, fixed_risk
from . import handoff


def synthetic_archive(*, altered=False):
    return artificial_archive("events", a2.FIRST) if altered else artificial_archive()


@contextmanager
def synthetic_dependencies():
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
def second_selector(journal=None, limits=None):
    from .selection import select

    def choose(buys, cash, covariance, gated, forced):
        options = {} if limits is None else {"limits": limits}
        result = select(
            buys, cash, covariance, gated, forced, journal=journal, **options
        )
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
    if out.resolve().is_relative_to(REPO):
        raise ValueError("Квитанции C2 хранятся вне репозитория")
    out.mkdir(mode=0o700)
    requested = []
    journal_path = out / handoff.JOURNAL
    try:
        identity = handoff.checked_identity()
        handoff.start_attempt(out, identity, "resume" if reviewed else "freeze")
        boundaries = (a2.FIRST, a2.SECOND)
        if reviewed:
            handoff.require_review(*reviewed, identity)
            boundaries = (*boundaries, a2.TERMINAL)
        with (
            localcontext() as money,
            threadpool_limits(limits=1),
            synthetic_dependencies(),
            journal_path.open("xb") as journal,
            second_selector(journal, limits),
            a2.archive_feed(
                partial(synthetic_archive, altered=altered), boundaries=boundaries
            ) as read,
            patch.object(a2, "handoff", handoff),
        ):
            money.prec = 40

            def read_checked(day):
                if day == a2.TERMINAL:
                    if reviewed is None or handoff.code_identity() != identity:
                        raise ValueError(
                            "Продолжение J2 не связано с проверенной попыткой"
                        )
                    expected = handoff.require_review(*reviewed, identity)
                    handoff.verify_replayed_files(out, expected)
                requested.append(str(day))
                return read(day)

            result = a2.run_stages(read_checked, out, identity, reviewed=reviewed)
        if result["status"] == handoff.AWAITING_REVIEW:
            handoff.check_journal(
                out, result["handoff"]["candidate_sha256"], required=True
            )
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
            },
        )
        raise
    if result["status"] not in (handoff.AWAITING_REVIEW, "complete"):
        _keep_partial(journal_path)
    result["requested_tape"] = requested
    handoff.write_receipt(out, "result", result)
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--synthetic", action="store_true", required=True)
    parser.add_argument(
        "--out", type=Path, required=True, help="Новый каталог квитанций"
    )
    parser.add_argument("--resume", type=Path, help="Искусственная заморозка J2")
    parser.add_argument(
        "--review-receipt", type=Path, help="Внешняя квитанция пересчета J2"
    )
    args = parser.parse_args()
    if (args.resume is None) != (args.review_receipt is None):
        parser.error("--resume и --review-receipt используются вместе")
    reviewed = None if args.resume is None else (args.resume, args.review_receipt)
    result = execute(args.out, reviewed=reviewed)
    print(result["status"], handoff.digest(result))
    if result["status"] not in (handoff.AWAITING_REVIEW, "complete"):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
