"""Достижимость положительного остатка в расширенной условной модели"""

from dataclasses import asdict, dataclass

from tape import Event, Quote, Start


@dataclass(frozen=True)
class Step:
    signal: str
    date: str
    price_status: str


@dataclass(frozen=True)
class Trace:
    entry: Step
    remaining_after_exits: tuple[Step, ...] = ()


@dataclass(frozen=True)
class Block:
    signal: str
    date: str
    event_kind: str
    event_status: str
    before: Trace | None


@dataclass(frozen=True)
class Position:
    trace: Trace | None = None
    block: Block | None = None

    @property
    def possible(self) -> bool:
        return self.trace is not None or self.block is not None


@dataclass(frozen=True)
class Transition:
    after: Position
    operation: str
    price_status: str
    limit_cents: int | None
    proved_exit: bool = False


def pass_events(position: Position, events: tuple[Event, ...], signal: str, day: str) -> Position:
    if not position.possible:
        return position
    bad = next((event for event in events if not event.supported), None)
    if bad is None:
        return position
    block = position.block or Block(signal, day, bad.kind, bad.status, position.trace)
    return Position(block=block)


def compare_limit(mark: Quote, close: Quote, buy: bool) -> tuple[str, int | None]:
    if mark.cents is None:
        return "UNKNOWN", None
    limit = 105 * mark.cents // 100 if buy else (95 * mark.cents + 99) // 100
    if close.cents is None:
        return "UNKNOWN", limit
    permitted = close.cents <= limit if buy else close.cents >= limit
    return ("ALLOWED" if permitted else "REFUSED"), limit


def step(position: Position, active: bool, first: bool, mark: Quote, close: Quote, signal: str, day: str) -> Transition:
    if not first or (not active and not position.possible):
        return Transition(position, "NONE", "NO_ATTEMPT", None)
    outcome, limit = compare_limit(mark, close, active)
    trace = position.trace
    if active:
        if trace is None and outcome != "REFUSED":
            # Ветвь с нулем до покупки существует независимо от прежней STOP-цепочки
            trace = Trace(Step(signal, day, outcome))
        return Transition(Position(trace, position.block), "BUY_TEST", outcome, limit)

    if outcome == "ALLOWED":
        after = Position(block=position.block)
        return Transition(after, "EXIT_REQUIRED", outcome, limit, proved_exit=not after.possible)
    if trace is not None:
        trace = Trace(trace.entry, (*trace.remaining_after_exits, Step(signal, day, outcome)))
    return Transition(Position(trace, position.block), "EXIT_REQUIRED", outcome, limit)


def holding_witness(position: Position, purpose: str) -> dict:
    if position.trace is not None:
        trace = position.trace
        uncertain = trace.entry.price_status == "UNKNOWN" or any(
            item.price_status == "UNKNOWN" for item in trace.remaining_after_exits
        )
        return dict(kind=purpose, status="CONDITIONAL" if not uncertain else "UNKNOWN",
                    trace=asdict(trace))
    if position.block is not None:
        return dict(kind=purpose, status="STOP", dependency=asdict(position.block))
    raise ArithmeticError("Нет истории для заявленной потребности в позиции")


def walk(start: Start) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    positions: dict[str, Position] = {}
    cleared: dict[str, str] = {}
    marks, closes, gaps, events = [], [], [], []
    seen, previous = set(), frozenset()
    empty = Position()
    for window in start.windows:
        for sid, quote in window.marks.items():
            active = sid in window.active
            position = positions.get(sid, empty)
            composition = ("RETURN" if sid in seen else "ENTRY") if active and sid not in previous else (
                "ACTIVE" if active else "EXITED" if sid in previous else "PRIOR"
            )
            need = active or position.possible
            row = dict(year=start.year, signal=window.signal, date=window.signal, security_id=sid,
                       phase="MARK", active=active, composition=composition,
                       possible_before=position.possible, supported_before=position.trace is not None,
                       blocked_before=position.block is not None, needed=need, status=quote.status, reason=quote.reason,
                       cents=quote.cents, last_proved_exit=cleared.get(sid))
            marks.append(row)
            if quote.status == "UNKNOWN":
                explanation = dict(kind="NO_POSITION_OR_ATTEMPT", status="NOT_REQUIRED")
                if active:
                    explanation = dict(kind="ACTIVE_SIGNAL", status="CONDITIONAL")
                elif need:
                    explanation = holding_witness(position, "MARK_FOR_POSSIBLE_HOLDING")
                gaps.append({**row, "explanation": explanation})
        seen.update(window.active)
        previous = window.active

        for index, day in enumerate(window.days):
            for sid, quote in day.closes.items():
                active = sid in window.active
                before = positions.get(sid, empty)
                today = day.events.get(sid, ())
                after_events = pass_events(before, today, window.signal, day.date)
                for event in today:
                    if not event.supported:
                        events.append(dict(year=start.year, signal=window.signal, date=day.date, security_id=sid,
                                           phase="EVENT", kind=event.kind, source_status=event.status,
                                           needed=before.possible, status="STOP" if before.possible else "NOT_REQUIRED",
                                           supported_before=before.trace is not None,
                                           explanation=(holding_witness(before, "EVENT_ON_POSSIBLE_HOLDING")
                                                        if before.possible else None)))
                transition = step(after_events, active, index == 0, window.marks[sid], quote, window.signal, day.date)
                after = transition.after
                if transition.proved_exit:
                    cleared[sid] = day.date
                positions[sid] = after
                attempt = transition.operation != "NONE"
                needed = attempt or after.possible
                row = dict(year=start.year, signal=window.signal, date=day.date, security_id=sid,
                           phase="CLOSE", active=active, first_session=index == 0,
                           possible_before=before.possible, supported_before=before.trace is not None,
                           blocked_before=before.block is not None, possible_after=after.possible,
                           supported_after=after.trace is not None, blocked_after=after.block is not None,
                           operation=transition.operation, price_test=transition.price_status, limit_cents=transition.limit_cents,
                           proved_exit=transition.proved_exit, needed=needed, status=quote.status, reason=quote.reason,
                           cents=quote.cents, last_proved_exit=cleared.get(sid))
                closes.append(row)
                if quote.status == "UNKNOWN":
                    if transition.operation == "BUY_TEST":
                        explanation = dict(kind="POSSIBLE_BUY_ATTEMPT", status="CONDITIONAL")
                    elif transition.operation == "EXIT_REQUIRED":
                        explanation = holding_witness(after_events, "POSSIBLE_REQUIRED_EXIT")
                    elif needed:
                        explanation = holding_witness(after, "CLOSE_FOR_POSSIBLE_HOLDING")
                    else:
                        explanation = dict(kind="NO_POSITION_OR_ATTEMPT", status="NOT_REQUIRED")
                    gaps.append({**row, "explanation": explanation})
    return marks, closes, gaps, events
