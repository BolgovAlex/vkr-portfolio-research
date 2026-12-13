"""Пересчет заморозки J2 из локальных файлов."""

from argparse import ArgumentParser
from pathlib import Path
from unittest.mock import patch

from .. import review as a2
from . import handoff, run


def replay_dependencies(source):
    if source == handoff.SYNTHETIC:
        return run.synthetic_dependencies()
    if source in (handoff.ARCHIVE, handoff.ARCHIVE_TEST):
        return run.archive_dependencies()
    raise ValueError("Неизвестный источник заморозки J2")


def reproduce(frozen, identity=None, *, source):
    current = handoff.checked_identity()
    if identity is not None and current != identity:
        raise ValueError("Код изменился перед пересчетом J2")
    bound = handoff.sealed(frozen, current, source=source)
    with (
        replay_dependencies(source),
        run.second_selector(),
        patch.object(a2, "handoff", handoff),
    ):
        receipt = a2.reproduce_decision(frozen, current)
    if (
        receipt != handoff.review_receipt(bound)
        or handoff.checked_identity() != current
        or handoff.sealed(frozen, current, source=source) != bound
    ):
        raise ValueError("Комплект или среда J2 изменились во время пересчета")
    return receipt


def reproduce_synthetic(frozen, identity=None):
    return reproduce(frozen, identity, source=handoff.SYNTHETIC)


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--archive", action="store_true")
    mode.add_argument("--synthetic", action="store_true")
    parser.add_argument("--frozen", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path, help="Новая квитанция JSON")
    args = parser.parse_args()
    out, frozen = args.out.resolve(), args.frozen.resolve()
    if out.is_relative_to(frozen) or any(
        (parent / ".git").exists() for parent in (out, *out.parents)
    ):
        parser.error("Внешняя квитанция J2 хранится отдельно от заморозки и Git")
    source = handoff.ARCHIVE if args.archive else handoff.SYNTHETIC
    result = reproduce(frozen, source=source)
    with out.open("xb") as stream:
        stream.write(handoff.payload(result))
    print("Независимый пересчет J2 совпал", handoff.digest(result))


if __name__ == "__main__":
    main()
