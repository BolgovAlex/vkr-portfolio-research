"""Подготовка входа R22 и резервирование подтвержденного пакета в модели PLAN_CLOSE"""

from datetime import date
from fractions import Fraction
import re
from typing import Any, NamedTuple


MODELS = ("H", "B", "M")
CENT_MICRO = 10_000
FEE_BP = 3
FEE = Fraction(FEE_BP, 10_000)
STOCK_CAP = Fraction(4, 5)
ISSUE_CAP = Fraction(1, 10)
SCENARIO_FLOOR = Fraction(1, 10**9)
SIGNS = {"buy": 1, "sell": -1, "top_buy": 1, "top_sell": -1}


class Refusal(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.issue = {"key": key, "reason": reason}


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise Refusal(status, key, reason)


def object_value(value: object, key: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
        raise Refusal("STOP", key, "ожидается словарь со строковыми ключами")
    return value


def amount(value: object, key: str, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise Refusal("STOP", key, f"ожидается целое число от {minimum}")
    return value


def iso_day(value: object, key: str) -> str:
    try:
        if isinstance(value, str) and date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise Refusal("STOP", key, "ожидается дата YYYY-MM-DD")


def index_signal(rows, signal, source):
    key = f"{signal}/{source}"
    require(isinstance(rows, list), key, "ожидается список строк")
    indexed = {}
    for row in rows:
        row = object_value(row, key)
        sid = row.get("security_id")
        require(isinstance(sid, str) and sid and row.get("signal") == signal, key,
                "пропущен выпуск или передана строка другого сигнала")
        require(sid not in indexed, f"{signal}/{sid}", f"повтор ключа {source}")
        indexed[sid] = row
    return indexed


def usd(micro):
    value, rest = divmod(micro, 1_000_000)
    return f"{value}.{rest:06d}".rstrip("0").rstrip(".")


def read_cents(value, key):
    require(isinstance(value, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value),
            key, "нужна положительная отметка USD в целых центах")
    exact = Fraction(value) * 100
    require(exact.denominator == 1 and exact > 0, key, "отметка не лежит на положительной сетке центов")
    return exact.numerator


class Mark(NamedTuple):
    cents: int | None
    next_session: str
    reason: str


class Signal(NamedTuple):
    active: tuple[str, ...]
    known: frozenset[str]
    marks: dict[str, Mark]


def signal_inputs(signal, universe, marks):
    u = index_signal(universe, signal, "universe")
    m = index_signal(marks, signal, "marks")
    require(m.keys() <= u.keys(), f"{signal}/marks", "отметка для выпуска вне известного состава")
    ordered = []
    for sid, row in u.items():
        key = f"{signal}/{sid}"
        flag, ordinal = row.get("active"), row.get("ordinal")
        require(flag in ("0", "1"), key, "отсутствует признак активности")
        if flag == "1":
            require(isinstance(ordinal, str) and ordinal in tuple(map(str, range(1, 17))), key,
                    "неверный порядковый номер активного выпуска")
            ordered.append((int(ordinal), sid))
        else:
            require(ordinal == "", key, "порядковый номер у неактивного выпуска")
    require(len(ordered) >= 16, f"{signal}/universe", "неполный активный состав", "UNKNOWN")
    require(sorted(n for n, _ in ordered) == list(range(1, 17)), f"{signal}/universe",
            "ожидаются 16 различных порядковых номеров")
    active = tuple(sid for _, sid in sorted(ordered))
    require(active == tuple(sorted(active)), f"{signal}/universe", "порядок R22 расходится с ordinal")

    parsed = {}
    for sid, row in m.items():
        key = f"{signal}/{sid}"
        require(row.get("active") == u[sid]["active"] and row.get("ordinal") == u[sid]["ordinal"], key,
                "отметка относится к другому составу")
        require(row.get("signal_at_utc") == signal + "T23:00:00+00:00", key, "отметка другого времени сигнала")
        following = iso_day(row.get("next_session"), key)
        require(following > signal and row.get("source_next_session") == following, key,
                "расхождение следующей даты по календарному ключу")
        admitted, admission, value = row.get("nominal_mark_admitted"), row.get("admission"), row.get("mark_usd")
        if admitted == "1":
            require(admission == "CONDITIONAL" and row.get("mark_status") == "conditional_nominal_close",
                    key, "цена расходится со статусом допуска")
            parsed[sid] = Mark(read_cents(value, key), following, "")
        else:
            reason = row.get("mark_status")
            require(admitted == "0" and admission == "UNKNOWN" and value == "" and isinstance(reason, str) and reason,
                    key, "противоречивая запись недостающей отметки")
            parsed[sid] = Mark(None, following, reason)
    require(len({mark.next_session for mark in parsed.values()}) <= 1, f"{signal}/marks",
            "разные следующие сессии сигнала")
    return Signal(active, frozenset(u), parsed)


def open_amount(rows, signal, field, key):
    require(isinstance(rows, list), key, "нужен список денежных требований")
    seen, total = set(), 0
    for row in rows:
        row = object_value(row, key)
        sid = row.get("security_id")
        require(isinstance(sid, str) and sid, key, "требование без выпуска")
        origin = iso_day(row.get("origin"), f"{key}/{sid}/origin")
        item = f"{key}/{sid}/{origin}"
        require(origin <= signal and (sid, origin) not in seen, item, "будущая дата или повтор требования")
        seen.add((sid, origin))
        require(field in row, item, f"пропущено поле {field}")
        due = row[field]
        if field != "release" or due is not None:
            due_date = iso_day(due, item)
            require(due_date > origin or field == "planned" and due_date == origin,
                    item, "неверный срок требования относительно даты возникновения")
        total += amount(row.get("amount_micro"), item)
    return total


class Account(NamedTuple):
    cash: int
    unsettled: int
    rights: int
    stock: dict[str, int]
    marks: dict[str, int]
    nav: int


def closed_account(raw, model, signal):
    key = f"{model}/{signal}/account"
    raw = object_value(raw, key)
    require(raw.get("model") == model and raw.get("date") == signal, key, "счет другой книги или даты")
    cash = amount(raw.get("cash_micro"), key + "/cash_micro")
    nav = amount(raw.get("nav_micro"), key + "/nav_micro", 1)
    stock = object_value(raw.get("stock"), key + "/stock")
    marks = object_value(raw.get("marks_cents"), key + "/marks_cents")
    require(stock.keys() == marks.keys(), key, "наборы позиций и отметок не совпадают")
    equity = 0
    for sid, shares in stock.items():
        require(isinstance(sid, str) and sid, key, "позиция без выпуска")
        equity += amount(shares, f"{key}/{sid}/stock", 1) * amount(marks[sid], f"{key}/{sid}/marks_cents", 1) * CENT_MICRO
    unsettled = open_amount(raw.get("unsettled"), signal, "release", key + "/unsettled")
    rights = open_amount(raw.get("rights"), signal, "planned", key + "/rights")
    require(cash + unsettled + rights + equity == nav, key + "/nav_micro", "NAV расходится с четырьмя компонентами")
    return Account(cash, unsettled, rights, stock, marks, nav)


def decision_marks(market, account, key):
    absent = sorted(account.stock.keys() - market.known)
    if absent:
        raise Refusal("UNKNOWN", f"{key}/{absent[0]}", "положительная позиция отсутствует в известном составе")
    required = set(market.active) | account.stock.keys()
    usable, issues, diagnostics = {}, [], []
    for sid in sorted(market.known):
        mark = market.marks.get(sid)
        item = f"{key}/{sid}"
        if mark is not None and mark.cents is not None:
            require(sid not in account.marks or account.marks[sid] == mark.cents, item,
                    "отметки счета и сигнала расходятся")
            if sid in required:
                usable[sid] = mark
            continue
        diagnostic = {"key": item, "reason": mark.reason if mark else "нет строки сигнальной отметки"}
        (issues if sid in required else diagnostics).append(diagnostic)
    return usable, issues, diagnostics


def check_markowitz_face(active, current, weights, labels, risky_active):
    """Геометрия заданной грани N3 без оценки стационарности"""
    key = "markowitz/face"
    active = set(active)
    require(weights.keys() == current.keys() and labels.keys() == active and active <= current.keys()
            and type(risky_active) is bool, key, "ключи грани и долей расходятся")
    require(all(u >= 0 for u in current.values()) and sum(current.values()) <= 1, key,
            "неверные текущие доли")
    require(all(weights[sid] == 0 for sid in weights.keys() - active), key, "ненулевая доля обязательного выхода")
    turnover = sum(abs(weights[sid] - u) for sid, u in current.items())
    capital = 1 - FEE * turnover
    total_slack = STOCK_CAP * capital - sum(weights.values())
    require(capital > 0 and total_slack >= 0 and (total_slack == 0) == risky_active, key,
            "капитал с расходами или грань общего потолка расходятся")
    for sid in sorted(active):
        label = labels[sid]
        w, u = weights[sid], current[sid]
        upper_slack = ISSUE_CAP * capital - w
        require(label in ("zero", "hold", *SIGNS) and w >= 0 and upper_slack >= 0
                and (upper_slack == 0) == label.startswith("top_"), f"{key}/{sid}",
                "метка или индивидуальный потолок расходятся")
        if label == "zero":
            correct = w == 0
        elif label == "hold":
            correct = w == u and u > 0
        else:
            correct = w > 0 and SIGNS[label] * (w - u) > 0
        require(correct, f"{key}/{sid}", "знак изменения или равенство на грани расходятся")
    return capital


def markowitz_inputs(market, account, prices):
    current = {sid: Fraction(account.stock.get(sid, 0) * cents * CENT_MICRO, account.nav)
               for sid, cents in prices.items()}
    reps = {"exact": current, "binary64": {sid: Fraction(float(weight)) for sid, weight in current.items()}}
    labels = dict.fromkeys(market.active, "zero")
    weights = dict.fromkeys(current, Fraction(0))
    representations = {}
    for name, fractions in reps.items():
        item = {
            "current_weights": {sid: str(weight) for sid, weight in fractions.items()},
            "exit_turnover": str(sum(fractions[sid] for sid in fractions.keys() - labels.keys())),
        }
        try:
            capital = check_markowitz_face(market.active, fractions, weights, labels, False)
        except Refusal as error:
            item.update(status="UNKNOWN", issues=[error.issue])
        else:
            require(capital >= SCENARIO_FLOOR, "markowitz/face", "нижняя граница валовой стоимости нарушена")
            item.update(status="OK", zero_face_capital=str(capital))
        representations[name] = item
    return dict(active_ids=list(market.active), gamma=3, fee=str(FEE), stock_cap=str(STOCK_CAP),
                issue_cap=str(ISSUE_CAP), scenario_floor=str(SCENARIO_FLOOR),
                interpolation_modes=["separate", "once"], representations=representations, optimal_face="UNKNOWN")


def prepare(model, signal, market, account, marks) -> dict[str, Any]:
    state = dict(model=model, signal=signal, nav_usd=usd(account.nav), settled_usd=usd(account.cash),
                 unsettled_usd=usd(account.unsettled), rights_usd=usd(account.rights))
    holdings, quotes, prices = [], [], {}
    for sid, mark in marks.items():
        cents = mark.cents
        assert cents is not None
        prices[sid] = cents
        holdings.append(dict(model=model, signal=signal, security_id=sid,
                             held_shares=str(account.stock.get(sid, 0)), mark_usd=usd(cents * CENT_MICRO)))
        quote = dict(signal=signal, security_id=sid, active="1" if sid in market.active else "0",
                     signal_at_utc=signal + "T23:00:00+00:00")
        if model != "M":
            quote["next_session"] = mark.next_session
        quote["mark_usd"] = usd(cents * CENT_MICRO)
        quotes.append(quote)
    result: dict[str, Any] = dict(state=state, holdings=holdings, quotes=quotes)
    if model == "M":
        result["markowitz"] = markowitz_inputs(market, account, prices)
    return result


def limit_cents(price_cents, change):
    return 105 * price_cents // 100 if change > 0 else (95 * price_cents + 99) // 100


def purchase_micro(limit):
    return limit * (10_000 + FEE_BP)


def packet(targets, market, account, marks, key):
    targets = object_value(targets, key + "/targets")
    absent, extra = sorted(marks.keys() - targets.keys()), sorted(targets.keys() - marks.keys())
    if extra:
        raise Refusal("STOP", f"{key}/{extra[0]}", "цель вне состава решения")
    if absent:
        raise Refusal("UNKNOWN", f"{key}/{absent[0]}", "нет подтвержденной цели")
    raw_orders = []
    for sid, mark in marks.items():
        item = f"{key}/{sid}"
        target = object_value(targets[sid], item)
        rule = target.get("rule")
        require(rule != "UNKNOWN", item, "целевое количество не доказано", "UNKNOWN")
        require(rule in ("CELL", "HOLD"), item, "ожидается CELL или HOLD")
        shares = amount(target.get("shares"), item)
        held = account.stock.get(sid, 0)
        required_exit = sid not in market.active
        require(not required_exit or shares == 0, item, "цель обязательного выхода должна быть нулевой")
        require(rule != "HOLD" or held > 0 and held == shares, item, "HOLD требует неизменного положительного остатка")
        change = shares - held
        if change:
            assert mark.cents is not None
            raw_orders.append(dict(security_id=sid, held=held, change=change, limit_cents=limit_cents(mark.cents, change),
                                   required_exit=required_exit))
    reserve = sum(r["change"] * purchase_micro(r["limit_cents"]) for r in raw_orders if r["change"] > 0)
    orders = []
    for row in raw_orders:
        sent = row["change"]
        if sent > 0 and reserve > account.cash:
            sent = sent * account.cash // reserve
        if sent:
            orders.append({**row, "change": sent})
    final = sum(r["change"] * purchase_micro(r["limit_cents"]) for r in orders if r["change"] > 0)
    require(final <= account.cash, key + "/reserve_micro", "резерв превышает доступную кассу")
    return dict(orders=orders, reserve_micro=final)


def process(request: object) -> dict[str, Any]:
    """Принять один закрытый счет, не изменяя запрос и не читая источники"""
    try:
        request = object_value(request, "request")
        operation, model = request.get("op"), request.get("model")
        require(operation in ("prepare", "packet") and model in MODELS, "request", "неизвестны операция или книга")
        signal = iso_day(request.get("date"), "date")
        key = f"{model}/{signal}"
        account = closed_account(request.get("account"), model, signal)
        market = signal_inputs(signal, request.get("universe"), request.get("marks"))
        marks, issues, diagnostics = decision_marks(market, account, key)
        if issues:
            return dict(status="UNKNOWN", issues=issues, diagnostics=diagnostics)
        if operation == "prepare":
            result = prepare(model, signal, market, account, marks)
        else:
            result = packet(request.get("targets"), market, account, marks, key)
        return dict(status="OK", **result, diagnostics=diagnostics)
    except Refusal as error:
        return dict(status=error.status, issues=[error.issue])
