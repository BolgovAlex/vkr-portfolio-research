"""Постановка P37-J1 на замороженном условном архиве P19."""

import csv
import multiprocessing
import pickle
from argparse import ArgumentParser
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from decimal import Decimal as D
from decimal import localcontext
from functools import cached_property
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from threadpoolctl import threadpool_limits

from .. import run as p19
from ..exact_transfer import run as p23
from . import attribution, handoff
from .archive_wire import normalize_archive
from .handoff import check_receipt, digest, write_receipt
from .planning import PASSED, Signal, admit, joint_plan, standard
from .reproduce import check_inputs
from .selection import FEE, ROLES

GATE = p19.GATE
FIRST = date(2021, 6, 30)
FIRST_EXEC = date(2021, 7, 1)
SECOND = date(2021, 7, 30)
SECOND_EXEC = date(2021, 8, 2)
TERMINAL = date(2021, 8, 31)
EXECUTIONS = {FIRST: FIRST_EXEC, SECOND: SECOND_EXEC}
SEEDS = {
    str(FIRST): {"design": 81179, "independent_start": 21769},
    str(SECOND): {"design": 81180, "independent_start": 21869},
}
CAP = D("0.20")
INITIAL = D(100000)
MARK = "nominal_close_candidate_usd"
CONTRASTS = ("F", "M", "S")


def relevant_prices(day, names, held, prices):
    selected = {}
    for key in sorted(set(names) | held.keys()):
        price = prices.get(key)
        if price is None or not price.is_finite() or price <= 0:
            raise ValueError(f"Нет сигнальной цены {day} {key}")
        selected[key] = price
    return selected


def tape_through(tape, end, signals):
    """Доступные закрытия, события и статусы до заданной даты включительно."""
    (
        marks,
        events,
        frames,
        clocks,
        releases,
        quotes,
        halts,
        trades,
        instruments,
        files,
    ) = tape
    timestamps = marks.index.get_level_values("date")
    return (
        marks.loc[
            (pd.Timestamp(min(clocks)) <= timestamps)
            & (timestamps <= pd.Timestamp(end))
        ].copy(),
        {day: rows for day, rows in events.items() if day <= end},
        {day: frames[day] for day in signals},
        {day: clock for day, clock in clocks.items() if day <= end},
        {day: release for day, release in releases.items() if day <= end},
        {key: value for key, value in quotes.items() if key[0] <= end},
        {key for key in halts if key[0] <= end},
        {key for key in trades if key[0] <= end},
        instruments,
        files,
    )


@dataclass(eq=False)
class Archive:
    tape: tuple
    settings: dict
    windows: dict
    rights: object
    config: dict
    rule: dict
    profile: dict
    grid: tuple
    design_seeds: dict
    risk_seeds: dict
    policy_settings: dict

    retries: list = field(default_factory=list)
    scenarios: dict = field(default_factory=dict)
    designs: dict = field(default_factory=dict, init=False)

    @cached_property
    def native_choose(self):
        day_by_seed = {seed: day for day, seed in self.risk_seeds.items()}
        return p19.ANNUAL.bounded_orders(
            self.profile, self.config, day_by_seed, CAP, self.grid
        )

    def design_at(self, day):
        if day not in self.designs:
            context = p19.ANNUAL.year.retry_certified_design(
                self.windows[day],
                self.rule,
                self.config,
                self.design_seeds[day],
                self.retries,
            )
            self.scenarios[str(day)] = p19.verify_draws(
                self.design_seeds[day], self.risk_seeds[day], context, self.config
            )
            self.designs[day] = context
        return self.designs[day]

    def through(self, end):
        days = tuple(day for day in self.tape[2] if day <= end)
        rights = replace(
            self.rights,
            valuation_only=frozenset(
                key for key in self.rights.valuation_only if key[0] <= end
            ),
        )
        return replace(
            self,
            tape=tape_through(self.tape, end, days),
            windows={day: window for day, window in self.windows.items() if day <= end},
            rights=rights,
        )

    def advance(self, remainder):
        self.tape, self.windows, self.rights = (
            remainder.tape,
            remainder.windows,
            remainder.rights,
        )

    def snapshot(self, day, point):
        marks, _, frames, *_ = self.tape
        frame = frames[day].set_index("security_id", verify_integrity=True)
        prices = {
            key: D(str(value))
            for key, value in frame.close_nominal_candidate_usd.items()
        }
        held = {key: D(quantity) for key, quantity in point["positions"].items()}
        if held:
            closing = marks.loc[pd.Timestamp(day), MARK]
            prices.update({key: D(str(closing.get(key, "NaN"))) for key in held})
        nav, cash = D(point["nav_usd"]), D(point["settled_cash_usd"])
        if not 0 <= cash <= nav or nav <= 0:
            raise ValueError(f"Неверное состояние расчетной кассы на {day}")
        eligible = relevant_prices(day, self.design_at(day)[0], held, prices)
        return Signal(
            day,
            self.risk_seeds[day],
            held,
            eligible,
            nav,
            cash,
            D(self.settings["limit_band"]),
        )

    def replay(self, batches, end):
        """Повторить закрепленные заявки без вызова функции выбора."""
        chosen_days = tuple(batches)
        tape = tape_through(self.tape, end, chosen_days)
        settings = {
            **self.settings,
            "last_session": str(end),
            "last_signal": str(max(chosen_days)),
        }
        by_seed = {signal.seed: (signal, batch) for signal, batch in batches.values()}

        def frozen(
            context,
            _profile,
            _config,
            method,
            held,
            prices,
            nav,
            cash,
            fee,
            band,
            _grid,
            seed,
        ):
            signal, batch = by_seed[seed]
            eligible = relevant_prices(signal.day, context[0], held, prices)
            actual = Signal(signal.day, seed, held, eligible, nav, cash, band)
            if actual != signal or method != "equal" or fee != FEE:
                raise ValueError(
                    f"Сигнальная книга расходится с замороженной на {signal.day}"
                )
            return batch.weights, list(batch.orders), dict(batch.audit)

        with self.rights.adapt(), patch.object(GATE, "choose_orders", frozen):
            account = GATE.ledger_case(
                "equal",
                tape,
                settings,
                self.design_at,
                self.risk_seeds.__getitem__,
                self.grid,
                self.config,
                self.profile,
            )
            book = p19.cash_prefix.pack_book(account, tape)
        flows, pending_claims = p19.settlement.cash_transitions(book, INITIAL)
        return {
            **book,
            "cash_transitions": {str(day): row for day, row in flows.items()},
            "open_dividends": pending_claims,
        }

    def terminal_prices(self, end):
        marked = self.tape[0].loc[pd.Timestamp(end), MARK].dropna()
        return {key: D(str(value)) for key, value in marked.items()}

    def standard(self, signal, *, first):
        with self.rights.adapt():
            return standard(
                signal,
                self.design_at(signal.day),
                GATE,
                self.config,
                self.profile,
                self.grid,
                self.native_choose,
                self.policy_settings,
                first=first,
            )

    def joint(self, signal, native, reference):
        return joint_plan(signal, self.design_at(signal.day), native, reference)

    def admit(self, signal, orders, reference):
        with self.rights.adapt():
            return admit(
                signal,
                self.design_at(signal.day),
                orders,
                GATE,
                self.config,
                self.profile,
                reference,
                self.policy_settings,
            )


def prepare_archive():
    received, parent, accepted, prior, *_ = p23.prepare()
    if received["calendar_sha256"] != parent["calendar_sha256"]:
        raise ValueError("Календарь P23 и P19 расходится")
    calendar = p19.ROOT / "research/s04_next/month_end_application.csv"
    with calendar.open(newline="") as stream:
        remaining = [
            row
            for row in csv.DictReader(stream)
            if row["signal_date"] > str(max(prior))
        ]
    next_pair = {
        date.fromisoformat(row["signal_date"]): date.fromisoformat(row["trade_date"])
        for row in remaining[:2]
    }
    if (
        len(remaining) < 3
        or next_pair != EXECUTIONS
        or date.fromisoformat(remaining[2]["signal_date"]) != TERMINAL
    ):
        raise ValueError("Протокол P37 расходится с последовательностью сигналов P19")
    parent["market"].update(
        first_signal=str(FIRST),
        first_execution=str(FIRST_EXEC),
        second_signal=str(SECOND),
        second_execution=str(SECOND_EXEC),
        last_mark=str(SECOND_EXEC),
    )
    parent["seeds"] = SEEDS
    original_through = GATE.through
    clocks = {}

    def record_calendar(tape, settings, end):
        # Подготовка рыночной ленты P19 выполняется отдельно от обеих функций выбора
        clocks.update(
            {day: stamp for day, stamp in tape[3].items() if FIRST <= day <= TERMINAL}
        )
        return original_through(tape, settings, end)

    with patch.object(GATE, "through", record_calendar):
        tape, settings, windows, rights, config, rule, profile, grid, design, risk = (
            p19.inputs(parent, accepted, EXECUTIONS)
        )
    if (
        sum(SECOND < day for day in clocks) != 22
        or sum(SECOND_EXEC < day for day in clocks) != 21
    ):
        raise ValueError("Ожидаются 22 сессии после сигнала и 21 после исполнения")
    if min(clocks) != FIRST or max(clocks) != TERMINAL:
        raise ValueError("Лента не покрывает утвержденные границы P37")
    if rights.spin_offs or rights.split_fractions:
        raise ValueError("Принятая лента P19 использует права другого типа")
    stronger = {
        "var_confidence": 0.99,
        "annual_loss_limit": 0.10,
        "drawdown_limit": 0.15,
        "drawdown_breach_budget": 0.05,
        "annual_volatility_limit": 0.15,
    }
    if profile != stronger or (
        config["selection_paths"],
        config["evaluation_paths"],
    ) != (768, 4096):
        raise ValueError("Изменился консервативный профиль P4")
    tape = (*tape[:3], clocks, *tape[4:])
    return Archive(
        tape,
        settings,
        {day: windows[day] for day in design},
        rights,
        config,
        rule,
        profile,
        grid,
        design,
        risk,
        parent["policy_settings"],
    )


def serve_archive(connection, prepare, boundaries):
    """Хранитель готовит архив P19 и выдает только запрошенный префикс."""
    with connection, localcontext() as money, threadpool_limits(limits=1):
        money.prec = 40
        try:
            archive = prepare()
            for boundary in boundaries:
                requested = connection.recv()
                if requested != boundary:
                    raise ValueError(f"Недопустимый порядок выдачи ленты {requested}")
                try:
                    view = normalize_archive(archive.through(boundary))
                    connection.send((view, None))
                except (
                    pickle.PicklingError,
                    AttributeError,
                    OSError,
                    TypeError,
                ) as error:
                    raise RuntimeError(
                        f"Ошибка передачи ленты на {boundary}: {type(error).__name__}: {error}"
                    ) from error
        except EOFError:
            return
        except (
            ArithmeticError,
            AssertionError,
            KeyError,
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
        ) as error:
            connection.send((None, f"{type(error).__name__}: {error}"))


@contextmanager
def archive_feed(prepare=prepare_archive, *, boundaries=(FIRST, SECOND)):
    context = multiprocessing.get_context("spawn")
    reader, writer = context.Pipe()
    keeper = context.Process(target=serve_archive, args=(writer, prepare, boundaries))
    keeper.start()
    writer.close()

    def read(boundary):
        try:
            reader.send(boundary)
            archive, error = reader.recv()
        except (EOFError, OSError) as exc:
            raise RuntimeError(
                f"Хранитель не передал ленту на {boundary}: {exc}"
            ) from exc
        if error is not None:
            raise RuntimeError(error)
        return archive

    try:
        yield read
    finally:
        reader.close()
        keeper.join(timeout=5)
        if keeper.is_alive():
            keeper.terminate()
            keeper.join()
        keeper.close()


def ledger_blocker(book, execution, signal, sessions):
    unknown = book["engine"]["unknown"]
    if unknown is not None and unknown["day"] <= str(execution):
        return unknown
    orders = book["execution"][str(signal)]["orders"]
    for row in orders:
        if row["status"] in ("unknown_price_or_event", "insufficient_settled_cash"):
            return {
                "day": str(execution),
                "key": row["security_id"],
                "reason": row["status"],
            }
    audit = book["decisions"][str(signal)].get("after_trade")
    if not audit or not audit["fixed_target_passed"]:
        return {"day": str(execution), "reason": "achieved_positions_risk_failed"}
    if unknown is not None:
        return unknown
    if tuple(row["date"] for row in book["daily"]) != sessions:
        return {"reason": "incomplete_accounting_calendar"}
    return None


def prefix_fingerprint(book):
    """Отпечаток книги до заявки, с расчетами и правами этой даты."""
    boundary = str(SECOND)
    rows = [row for row in book["daily"] if str(row["date"]) <= boundary]
    return digest(
        {
            "daily": rows,
            "checkpoint": book["checkpoints"][str(SECOND)],
            "fills": [row for row in book["fills"] if str(row[0]) <= boundary],
            "dated_rights": [
                row for row in book["dated_rights"] if str(row["date"]) <= boundary
            ],
            "first_execution": book["execution"][str(FIRST)],
            "cash_transitions": {
                day: row
                for day, row in book["cash_transitions"].items()
                if day <= boundary
            },
            "pending_sales": {
                release: [row for row in batch if str(row["execution_day"]) <= boundary]
                for release, batch in book["sale_proceeds_by_release"].items()
                if any(str(row["execution_day"]) <= boundary for row in batch)
            },
        }
    )


def with_positions(book, end):
    return {**book, "daily": [*book["daily"][:-1], book["checkpoints"][str(end)]]}


def summarize(books, roles, terminal_prices, start_nav):
    """Сверить и разложить три контраста по готовым денежным книгам."""
    points = {key: book["checkpoints"][str(TERMINAL)] for key, book in books.items()}
    cohorts = {
        key: attribution.cohort(
            with_positions(book, TERMINAL), terminal_prices, SECOND_EXEC
        )
        for key, book in books.items()
    }
    a = roles["J"]
    comparisons = {}
    for control in CONTRASTS:
        b = roles[control]
        comparison = attribution.compare(
            points[a], points[b], cohorts[a], cohorts[b], start_nav
        )
        comparison["first_equal_stage"] = (
            "orders"
            if a == b
            else None
            if comparison["different_execution"]
            else "fills"
        )
        comparisons[f"J-{control}"] = comparison

    buys = {}
    for key, row in cohorts.items():
        buys[key] = {
            field: value
            for field, value in row.items()
            if field not in ("common_positions", "common_rights", "sales")
        }
    return comparisons, buys


def second_decision(archive, signal, common_fingerprint):
    native, reference = archive.standard(signal, first=False)
    orders, selection = archive.joint(signal, native, reference)
    return reference, {
        "signal": asdict(signal),
        "scenarios": archive.scenarios[str(signal.day)],
        "common_prefix_sha256": common_fingerprint,
        "reference": asdict(reference),
        "orders": orders,
        "selection": selection,
        "order_sha256_by_role": {role: digest(rows) for role, rows in orders.items()},
    }


def second_admission(archive, signal, reference, decision, decision_sha256):
    roles = decision["order_sha256_by_role"]
    admitted, rejected = {}, {}
    for role in ROLES:
        key = roles[role]
        if key in admitted or key in rejected:
            continue
        batch, reason = archive.admit(signal, decision["orders"][role], reference)
        if reason is None:
            admitted[key] = batch
        else:
            rejected[key] = reason
    return admitted, {
        "decision_sha256": decision_sha256,
        "admitted": {key: asdict(batch) for key, batch in admitted.items()},
        "rejected": rejected,
        "reference_fallback": asdict(reference) if rejected else None,
    }


def run_stages(read_tape, out, identity, *, reviewed=None):
    """Заморозить вторую заявку и продолжить только при независимом допуске."""
    archive = read_tape(FIRST)
    initial_point = {"positions": {}, "nav_usd": INITIAL, "settled_cash_usd": INITIAL}
    first = archive.snapshot(FIRST, initial_point)
    _, first_batch = archive.standard(first, first=True)
    data = {
        "first": {"signal": asdict(first), "package": asdict(first_batch)},
        "scenarios": archive.scenarios,
        "solver_retries": archive.retries,
    }
    first_receipt = write_receipt(out, "first-decision", data["first"])
    data["first_decision_sha256"] = first_receipt[1]
    if first_batch.audit.get("status") != PASSED:
        return {
            **data,
            "status": "blocked_before_execution",
            "blocker": first_batch.audit,
        }
    first_batches = {FIRST: (first, first_batch)}
    check_receipt(first_receipt)
    archive.advance(read_tape(SECOND))
    common = archive.replay(first_batches, SECOND)
    prefix_log = write_receipt(out, "common-book", common)
    data["common_book_sha256"] = prefix_log[1]
    early = ledger_blocker(common, FIRST_EXEC, FIRST, tuple(archive.tape[3]))
    if early:
        return {**data, "status": "blocked_common_prefix", "blocker": early}

    second_point = common["checkpoints"][str(SECOND)]
    common_fingerprint = prefix_fingerprint(common)
    second = archive.snapshot(SECOND, second_point)
    reference, submission = second_decision(archive, second, common_fingerprint)
    decision = submission["selection"]
    data["second"] = submission
    second_receipt = write_receipt(out, "second-decision", submission)
    data["second_decision_sha256"] = second_receipt[1]
    if decision["status"] not in ("selected", "no_robust_candidate"):
        return {**data, "status": "blocked_selection", "blocker": decision["reason"]}

    roles = submission["order_sha256_by_role"]
    admitted, acceptance = second_admission(
        archive, second, reference, submission, second_receipt[1]
    )
    admission = write_receipt(out, "second-admission", acceptance)
    data["second_admission_sha256"] = admission[1]
    if acceptance["rejected"]:
        return {
            **data,
            "status": "blocked_admission",
            "blocker": acceptance["rejected"],
        }

    handoff.save_second_inputs(out, archive, second)
    receipts = (first_receipt, prefix_log, second_receipt, admission)
    for receipt in receipts:
        check_receipt(receipt)
    if reviewed is None:
        return {
            **data,
            "status": handoff.AWAITING_REVIEW,
            "handoff": handoff.binding(out, identity),
        }

    frozen, review_path = reviewed
    if handoff.code_identity() != identity:
        raise ValueError("Код изменился после начала возобновления")
    expected = handoff.require_review(frozen, review_path, identity)
    handoff.verify_replayed_files(out, expected)
    data["reviewed_handoff"] = expected
    archive.advance(read_tape(TERMINAL))
    sessions = tuple(archive.tape[3])
    books, blockers = {}, {}
    for key, batch in admitted.items():
        for receipt in receipts:
            check_receipt(receipt)
        book = archive.replay({**first_batches, SECOND: (second, batch)}, TERMINAL)
        if prefix_fingerprint(book) != common_fingerprint:
            raise ValueError("Ветка изменила общую книгу до второй заявки")
        write_receipt(out, f"book-{key}", book)
        books[key] = book
        blocker = ledger_blocker(book, SECOND_EXEC, SECOND, sessions)
        if blocker:
            blockers[key] = blocker

    data["book_sha256_by_role"] = {
        role: digest(books[key]) for role, key in roles.items()
    }
    if blockers:
        boundaries = [row["day"] for row in blockers.values() if "day" in row]
        last = min(book["daily"][-1]["date"] for book in books.values())
        if boundaries:
            last = min(last, max(day for day in sessions if str(day) < min(boundaries)))
        return {
            **data,
            "status": "blocked_replay",
            "blocker": blockers,
            "confirmed_through": last,
        }

    comparisons, buy_details = summarize(
        books, roles, archive.terminal_prices(TERMINAL), second.nav
    )
    extension = (
        decision["status"] == "selected"
        and all(
            row["different_execution"] and row["log_growth_delta"] > 0
            for row in comparisons.values()
        )
        and (comparisons["J-M"]["composition_usd"] or 0) > 0
    )
    return {
        **data,
        "status": "complete",
        "comparisons": comparisons,
        "basis_signal_nav_usd": second.nav,
        "realized_baskets_by_order_sha256": buy_details,
        "eligible_for_review_of_extension": extension,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, required=True, help="Новый каталог квитанций"
    )
    parser.add_argument(
        "--run-archive",
        action="store_true",
        required=True,
        help="Отдельный запуск на утвержденном окне после разрешения штаба",
    )
    parser.add_argument("--resume", type=Path, help="Каталог замороженной первой фазы")
    parser.add_argument(
        "--review-receipt", type=Path, help="Квитанция независимого повтора"
    )
    args = parser.parse_args()
    if (args.resume is None) != (args.review_receipt is None):
        parser.error("--resume и --review-receipt используются вместе")
    reviewed = None if args.resume is None else (args.resume, args.review_receipt)
    args.out.mkdir()
    identity = handoff.code_identity()
    handoff.start_attempt(args.out, identity, "resume" if reviewed else "freeze")
    with localcontext() as money, threadpool_limits(limits=1):
        money.prec = 40
        try:
            check_inputs()
            boundaries = (FIRST, SECOND)
            if reviewed:
                handoff.require_review(*reviewed, identity)
                boundaries = (FIRST, SECOND, TERMINAL)
            with (
                archive_feed(boundaries=boundaries) as read_tape,
                patch.multiple(
                    p19.cash_prefix,
                    FIRST=FIRST,
                    SECOND=SECOND,
                    END=TERMINAL,
                    EXECUTIONS=EXECUTIONS,
                ),
                patch.multiple(
                    GATE,
                    ORIGIN=FIRST,
                    independent_assess=p19.cash_prefix.DEVELOPMENT.active_independent_assess,
                ),
            ):
                result = run_stages(read_tape, args.out, identity, reviewed=reviewed)
        except (
            ArithmeticError,
            AssertionError,
            KeyError,
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
        ) as error:
            write_receipt(
                args.out, "error", {"type": type(error).__name__, "detail": str(error)}
            )
            raise
    _, result_sha256 = write_receipt(args.out, "result", result)
    print(result["status"], result_sha256)
    if result["status"] not in (handoff.AWAITING_REVIEW, "complete"):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
