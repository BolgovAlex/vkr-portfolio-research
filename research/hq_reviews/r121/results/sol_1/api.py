"""Проверка сохраненного пакета на состоянии закрытия сигнала"""

from collections.abc import Mapping
from datetime import date


MODELS = ("H", "B", "M")
RESERVE_MICRO_PER_CENT = 10003
STATE_FIELDS = {"model", "date", "positions", "known_cash_micro", "cash_unknown"}
SUBMITTED_FIELDS = ("model", "signal", "execution", "issue", "held", "sent", "limit_cents", "required_exit")
OUTCOME_FIELDS = {"filled", "close_cents", "fee_micro", "release"}


def iso_day(value, source):
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{source}: ожидается дата YYYY-MM-DD") from error
    if parsed.isoformat() != value:
        raise ValueError(f"{source}: ожидается дата YYYY-MM-DD")
    return value


def integer(value, source):
    try:
        if type(value) is int or isinstance(value, str):
            return int(value)
    except ValueError as error:
        raise ValueError(f"{source}: ожидается целое число") from error
    raise ValueError(f"{source}: ожидается целое число")


def _issue(value, source):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{source}: неверный идентификатор выпуска")
    return value


def _flag(value, source):
    if type(value) is bool:
        return value
    if value in ("True", "False"):
        return value == "True"
    raise ValueError(f"{source}: ожидается True или False")


def packet(state, submitted):
    """Вернуть резерв и условные лоты для одного сохраненного сигнала"""
    if not isinstance(state, Mapping) or not STATE_FIELDS <= state.keys():
        raise ValueError("state: отсутствуют обязательные поля счета")
    model, signal = state["model"], iso_day(state["date"], "state.date")
    if model not in MODELS:
        raise ValueError("state.model: неизвестная книга")
    cash, cash_unknown = state["known_cash_micro"], state["cash_unknown"]
    if type(cash) is not int or type(cash_unknown) is not bool:
        raise ValueError("state: known_cash_micro должен быть целым, cash_unknown логическим")
    positions = state["positions"]
    if not isinstance(positions, Mapping):
        raise ValueError("state.positions: требуется словарь входящих остатков")
    for issue, quantity in positions.items():
        _issue(issue, "state.positions")
        if type(quantity) is not int or quantity <= 0:
            raise ValueError(f"state.positions/{issue}: ожидается положительное целое количество")
    if not isinstance(submitted, list):
        raise ValueError("submitted: требуется список строк пакета")

    post, seen, plan, reserve = dict(positions), set(), None, 0
    for index, row in enumerate(submitted, 1):
        source = f"submitted[{index}] {model}/{signal}"
        if not isinstance(row, Mapping) or not set(SUBMITTED_FIELDS) <= row.keys():
            raise ValueError(f"{source}: отсутствуют обязательные поля подачи")
        if OUTCOME_FIELDS & row.keys():
            raise ValueError(f"{source}: в срезе сигнала присутствуют поля результата исполнения")
        if (row["model"], row["signal"]) != (model, signal):
            raise ValueError(f"{source}: строка принадлежит другому пакету")
        execution = iso_day(row["execution"], f"{source}.execution")
        if execution <= signal or (plan is not None and execution != plan):
            raise ValueError(f"{source}: несогласованная плановая сессия")
        plan = execution
        issue = _issue(row["issue"], f"{source}.issue")
        if issue in seen:
            raise ValueError(f"{source}: повтор подачи по выпуску {issue}")
        seen.add(issue)
        held, sent, limit = (integer(row[field], f"{source}.{field}") for field in ("held", "sent", "limit_cents"))
        required_exit = _flag(row["required_exit"], f"{source}.required_exit")
        if held != positions.get(issue, 0):
            raise ValueError(f"{source}/{issue}: held расходится с входящим остатком")
        after = held + sent
        if sent == 0 or limit <= 0 or after < 0:
            raise ValueError(f"{source}/{issue}: неверный знак, лимит или продажа сверх входящих акций")
        if required_exit and (sent >= 0 or after != 0):
            raise ValueError(f"{source}/{issue}: обязательный выход должен закрыть входящую позицию")
        if sent > 0:
            reserve += sent * limit * RESERVE_MICRO_PER_CENT
        if after > 0:
            post[issue] = after
        else:
            post.pop(issue)
    margin = cash - reserve
    coverage = "COVERED" if margin >= 0 else "UNKNOWN" if cash_unknown else "SHORT"
    return dict(model=model, signal=signal, lines=len(submitted), reserve_micro=reserve,
                known_margin_micro=margin, coverage=coverage, post_if_all=dict(sorted(post.items())))
