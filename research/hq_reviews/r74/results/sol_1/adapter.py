"""Подготовить отметки сигнала и сверить собственную оценку счета"""

from datetime import date


CENT_MICRO = 10_000
MODELS = ("H", "B", "M")
MONEY = ("cash_micro", "pending_micro", "rights_micro", "nav_micro")


def signal_date(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def refuse(status, reason, **details):
    return dict(status=status, reason=reason, **details)


def process(request: dict) -> dict:
    """Вернуть порядок активных, обязательные выходы и одну оценку акций"""
    if not isinstance(request, dict) or request.get("op") != "decision_marks":
        return refuse("STOP", "ожидается запрос decision_marks")
    model, signal, rows = (request.get(key) for key in ("model", "signal", "rows"))
    if (model is not None and model not in MODELS) or (signal is not None and not signal_date(signal)):
        return refuse("STOP", "неверная книга или дата сигнала")
    if rows is not None and not isinstance(rows, list):
        return refuse("STOP", "rows должен быть списком")
    money: dict[str, int] = {}
    missing_input = [key for key, value in (("model", model), ("signal", signal), ("rows", rows)) if value is None]
    for key in MONEY:
        value = request.get(key)
        if value is None:
            missing_input.append(key)
        elif type(value) is not int or value < 0 or (key == "nav_micro" and value == 0):
            return refuse("STOP", f"неверная денежная сумма {key}")
        else:
            money[key] = value
    if rows is None:
        return refuse("UNKNOWN", "нет входного среза", missing_fields=missing_input)

    active, exits, seen = [], [], set()
    checked_marks: dict[str, int] = {}
    missing_mark, missing_prior = [], []
    equity_lower_micro = 0
    unpriced_holding = False
    for row in rows:
        if not isinstance(row, dict):
            return refuse("STOP", "строка среза должна быть словарем")
        sid, member, held = (row.get(key) for key in ("security_id", "active", "held"))
        mark, prior = (row.get(key) for key in ("mark_cents", "prior_cents"))
        if not isinstance(sid, str) or not sid or sid != sid.strip() or sid in seen:
            return refuse("STOP", "пустой, неверный или повторный код выпуска")
        seen.add(sid)
        if type(member) is not bool or type(held) is not int or held < 0:
            return refuse("STOP", f"неверный признак активности или остаток {sid}")
        if any(value is not None and (type(value) is not int or value <= 0) for value in (mark, prior)):
            return refuse("STOP", f"отметка {sid} должна быть положительным целым числом центов")
        if held == 0 and prior is not None:
            return refuse("STOP", f"предыдущая оценка {sid} передана при нулевом остатке")
        if member:
            active.append(sid)
        elif held:
            exits.append(sid)
        if member or held:
            if mark is None:
                missing_mark.append(sid)
            else:
                checked_marks[sid] = mark
        if held:
            if prior is None:
                missing_prior.append(sid)
            elif mark is not None and mark != prior:
                return refuse("STOP", f"отметка {sid} расходится с собственной оценкой того же закрытия")
            # Одна известная отметка ограничивает NAV, но не закрывает пропуск второй
            known_price = prior if prior is not None else mark
            if known_price is None:
                unpriced_holding = True
                equity_lower_micro += held * CENT_MICRO
            else:
                equity_lower_micro += held * known_price * CENT_MICRO

    if len(active) > 16:
        return refuse("STOP", "ожидаются ровно 16 разных активных выпусков")
    nav = money.get("nav_micro")
    if nav is not None:
        known_money = sum(money[key] for key in MONEY[:-1] if key in money)
        nav_lower = equity_lower_micro + known_money
        nav_determined = len(active) == 16 and len(money) == len(MONEY) and not unpriced_holding
        if nav < nav_lower or (nav_determined and nav != nav_lower):
            return refuse("STOP", "NAV расходится с акциями, кассой и двумя видами требований")
    if len(active) < 16:
        missing_input.append("active_rows")
    if missing_input or missing_mark or missing_prior:
        return refuse("UNKNOWN", "собственный срез не полон", missing_fields=missing_input,
                      missing_mark_ids=missing_mark, missing_prior_ids=missing_prior)

    ordered_exits = sorted(exits)
    return dict(status="OK", active_ids=active, exits=ordered_exits, equity_micro=equity_lower_micro,
                marks_cents={sid: checked_marks[sid] for sid in (*active, *ordered_exits)})
