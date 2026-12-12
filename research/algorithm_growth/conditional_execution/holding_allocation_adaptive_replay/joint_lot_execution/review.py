"""Независимый повтор второй заявки из замороженной книги и окна сценариев."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D
from decimal import localcontext
from pathlib import Path
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from tools.s09.s04_economic_rights import RightsTape

from . import handoff, run
from .planning import Signal
from .reproduce import check_inputs


def load_signal(frozen, submission, book):
    inputs = handoff.read_json(frozen / "second-inputs.json")
    saved = submission["signal"]
    day = date.fromisoformat(saved["day"])
    if (
        day != run.SECOND
        or saved["day"] != inputs["signal_date"]
        or saved["seed"] != run.SEEDS[str(day)]["independent_start"]
        or inputs["risk_seed"] != saved["seed"]
        or inputs["design_seed"] != run.SEEDS[str(day)]["design"]
    ):
        raise ValueError("Отсечка или зерна второй заявки расходятся")
    point = book["checkpoints"][str(day)]
    held = {key: D(value) for key, value in point["positions"].items()}
    prices = {key: D(value) for key, value in saved["prices"].items()}
    nav, cash = D(point["nav_usd"]), D(point["settled_cash_usd"])
    if (
        held != {key: D(value) for key, value in saved["held"].items()}
        or (nav, cash) != (D(saved["nav"]), D(saved["cash"]))
        or not 0 <= cash <= nav
        or nav <= 0
    ):
        raise ValueError("Позиции или деньги сигнала расходятся с общей книгой")
    names = tuple(inputs["names"])
    if prices != run.relevant_prices(day, names, held, prices):
        raise ValueError("Сигнальные цены содержат лишние строки")
    signal = Signal(day, saved["seed"], held, prices, nav, cash, D(saved["band"]))
    with (frozen / "second-window.npy").open("rb") as stream:
        raw = np.load(stream, allow_pickle=False)
    if raw.ndim != 2 or raw.shape[1] != len(names) or not np.isfinite(raw).all():
        raise ValueError("Окно сценариев не соответствует составу сигнала")
    archive = run.Archive(
        (),
        {},
        {day: (names, raw)},
        RightsTape(),
        inputs["config"],
        inputs["rule"],
        inputs["profile"],
        tuple(inputs["grid"]),
        {day: inputs["design_seed"]},
        {day: inputs["risk_seed"]},
        inputs["policy_settings"],
    )
    return archive, signal


def reproduce_decision(frozen, identity):
    bound = handoff.sealed(frozen, identity)
    book = handoff.read_json(frozen / "common-book.json")
    submission = handoff.read_json(frozen / "second-decision.json")
    first = handoff.read_json(frozen / "first-decision.json")
    execution = book["execution"][str(run.FIRST)]["orders"]
    if first["package"]["orders"] != [
        [row["security_id"], row["lots"], row["limit_usd"]] for row in execution
    ]:
        raise ValueError("Первая заявка расходится с общей книгой")
    common = run.prefix_fingerprint(book)
    if common != submission["common_prefix_sha256"]:
        raise ValueError("Расходится отпечаток общей книги")
    archive, signal = load_signal(frozen, submission, book)
    with (
        localcontext() as money,
        threadpool_limits(limits=1),
        patch.object(
            run.GATE,
            "independent_assess",
            run.p19.cash_prefix.DEVELOPMENT.active_independent_assess,
        ),
    ):
        money.prec = 40
        reference, calculated = run.second_decision(archive, signal, common)
        decision_sha256 = handoff.digest(calculated)
        if decision_sha256 != bound["files_sha256"]["second-decision.json"]:
            raise ValueError("Независимый повтор разошелся во второй заявке")
        _, acceptance = run.second_admission(
            archive, signal, reference, calculated, decision_sha256
        )
        if handoff.digest(acceptance) != bound["files_sha256"]["second-admission.json"]:
            raise ValueError("Независимый повтор разошелся в допуске пакетов")
    if handoff.sealed(frozen, identity) != bound or handoff.code_identity() != identity:
        raise ValueError("Входы или код изменились во время независимого повтора")
    return handoff.review_receipt(bound)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--frozen", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path, help="Новая квитанция JSON")
    args = parser.parse_args()
    identity = handoff.code_identity()
    check_inputs()
    receipt = reproduce_decision(args.frozen, identity)
    with args.out.open("xb") as stream:
        stream.write(handoff.payload(receipt))
    print("Независимый повтор второй заявки и допуска совпал", handoff.digest(receipt))


if __name__ == "__main__":
    main()
