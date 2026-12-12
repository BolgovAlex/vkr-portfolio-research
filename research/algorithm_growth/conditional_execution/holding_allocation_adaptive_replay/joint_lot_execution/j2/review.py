"""Пересчет искусственной заморозки J2 без обращений к хранителю."""

from argparse import ArgumentParser
from pathlib import Path
from unittest.mock import patch

from .. import review as a2
from ..reproduce import REPO
from . import handoff
from .run import second_selector, synthetic_dependencies


def reproduce_synthetic(frozen, identity=None):
    current = handoff.checked_identity()
    if identity is not None and current != identity:
        raise ValueError("Код изменился перед пересчетом J2")
    with (
        synthetic_dependencies(),
        second_selector(),
        patch.object(a2, "handoff", handoff),
    ):
        return a2.reproduce_decision(frozen, current)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--synthetic", action="store_true", required=True)
    parser.add_argument("--frozen", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path, help="Новая квитанция JSON")
    args = parser.parse_args()
    if args.out.resolve().is_relative_to(REPO):
        parser.error("Внешняя квитанция C2 хранится вне репозитория")
    result = reproduce_synthetic(args.frozen)
    with args.out.open("xb") as stream:
        stream.write(handoff.payload(result))
    print("Независимый пересчет J2 совпал", handoff.digest(result))


if __name__ == "__main__":
    main()
