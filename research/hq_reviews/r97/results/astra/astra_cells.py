"""Проверка записанной грани и денежных порогов. Без вызова решения"""

from dataclasses import dataclass
from datetime import date
from fractions import Fraction as Q
import re

CENT = 10_000
USD = 1_000_000
FEE = Q(3, 10_000)
CODES = tuple(f"CUSIP.ZZ{i:07d}" for i in range(1, 18))
OPENING = {"H": (16,), "B": (4,)}
LATER = {"H": (1, 2, 3, 16), "B": (2, 3, 4, 5)}


class Issue(Exception):
    def __init__(self, key, reason, status="STOP"):
        super().__init__(reason)
        self.answer = {"status": status, "issues": [{"key": key, "reason": reason}]}


def need(test, key, reason, status="STOP"):
    if not test:
        raise Issue(key, reason, status)


def field(row, key):
    need(isinstance(row, dict), key, "Ожидается запись")
    need(row.get(key) is not None, key, "Нет обязательного значения", "UNKNOWN")
    return row[key]


def integer(row, key, minimum=0):
    x = field(row, key)
    need(type(x) is int and x >= minimum, key, "Неверное целое значение")
    return x


def stamp(value, key):
    need(isinstance(value, str), key, "Дата должна быть строкой")
    try:
        canonical = date.fromisoformat(value).isoformat()
    except ValueError:
        raise Issue(key, "Некорректная дата") from None
    need(canonical == value, key, "Ожидается YYYY-MM-DD")
    return value


def check_envelope(path):
    need(isinstance(path, dict) and path.get("synthetic") is True,
         "synthetic", "Разрешены только учебные записи")
    need(path.get("year") in ("2019", "2021"), "year", "Нет допуска к году")
    need(path.get("model") in ("H", "B"), "model", "Нужны H или B")
    year, model = path["year"], path["model"]
    through = stamp(field(path, "through"), "through")
    start = f"{int(year)-1}-12-31"
    need(start <= through <= year+"-12-31", "through", "За границей опыта")
    for section in ("daily", "lots", "orders", "claims"):
        data = field(path, section)
        need(isinstance(data, list), section, "Ожидается список")
        for r in data:
            need(isinstance(r, dict), section, "Ожидается запись")
            if section != "daily" or "security_id" in r:
                need(field(r, "security_id") in CODES, "security_id", "Вне учебного набора ZZ")
            if section in ("orders", "claims"):
                k = "origin" if section == "claims" else "date"
                need(start < stamp(field(r, k), k) <= through, k, "За границей префикса")
                if section == "claims" and r.get("pay_close") is not None:
                    need(r[k] <= stamp(r["pay_close"], "pay_close") <= through,
                         "pay_close", "За границей префикса")
    return year, model, through


def capital(row):
    raw = field(row, "capital")
    need(isinstance(raw, str) and re.fullmatch(r"[0-9]+(?:/[1-9][0-9]*)?", raw),
         "capital", "Нужна точная строка once/exact")
    value = Q(raw)
    need(0 < value <= 1, "capital", "Доля вне (0,1]")
    return value


def face(year, model, signal):
    # Номера столбцов из R93, календарная ротация 16 из 17 фиктивных кодов
    first = signal == f"{int(year)-1}-12-31"
    offset = 0 if first else int(signal[5:7])
    need(first or (signal[:4] == year and 1 <= offset <= 11), "signal", "Нет такой грани")
    order = (CODES+CODES)[offset:offset+16]
    ordinals = (OPENING if first else LATER)[model]
    return set(order), {order[j-1] for j in ordinals}


@dataclass(frozen=True)
class Snapshot:
    signal: str
    execution: str
    nav: int
    a: Q
    rows: dict
    top: set

    @property
    def goal(self):
        return self.nav*self.a/10

    def money(self, code):
        return self.goal if code in self.top else Q(0)

    def required(self, t):
        """NAV в микро-USD при общей цели t и фиксированных входящих суммах"""
        turnover = sum(abs((t if s in self.top else 0)-r["held"]*r["mark_cents"]*CENT)
                       for s, r in self.rows.items())
        return 10*t + FEE*turnover

    def margins(self, code):
        need(code in self.top, code, "Структурный ноль")
        r = self.rows[code]
        price = r["mark_cents"]*CENT
        low = r["target"]*price
        high = low+price
        down = self.nav-self.required(low)
        up = self.required(high)-self.nav
        # Входящие суммы и границы кратны центу, комиссия в целых микро-USD
        need(down.denominator == up.denominator == 1 and down >= 0 and up > 0,
             code, "Неверные границы лота")
        return dict(lower_micro=low, upper_micro=high,
                    goal_down_micro=str(self.goal-low), goal_up_micro=str(high-self.goal),
                    fixed_a_down_micro=str(10*(self.goal-low)/self.a),
                    fixed_a_up_micro=str(10*(high-self.goal)/self.a),
                    safe_loss_micro=int(down), first_loss_micro=int(down)+1,
                    first_gain_micro=int(up))


def snapshot(year, model, signal, execution, rows):
    active, top = face(year, model, signal)
    need(rows, signal, "Нет строк целей", "UNKNOWN")
    need(active <= rows.keys(), signal, "Неполный активный состав", "UNKNOWN")
    source = next(iter(rows.values()))
    v, a = integer(source, "nav_micro", 1), capital(source)
    result = Snapshot(signal, execution, v, a, rows, top)
    for code, r in rows.items():
        need(integer(r, "nav_micro", 1) == v and capital(r) == a,
             signal, "Несогласованные NAV или доля капитала")
        held = integer(r, "held")
        forced = integer(r, "forced")
        need(forced == int(code not in active) and (not forced or held > 0),
             code, "Неверный признак обязательного выхода")
        price = integer(r, "mark_cents", 1)*CENT
        target = integer(r, "target")
        need(target == result.money(code)//price, code, "Цель вне подтвержденной целой ячейки")
    need(result.required(result.goal) == v, signal, "Нарушена связь NAV, доли и комиссии")
    return result


def confirmed(path, scope):
    year, model, through = scope
    start = f"{int(year)-1}-12-31"
    dates, executions = set(), {}
    for d in path["daily"]:
        close = stamp(field(d, "date"), "date")
        need(start < close <= through and close not in dates, close, "Повтор или выход за префикс")
        dates.add(close)
        need("signal" in d, close, "Нет поля сигнала", "UNKNOWN")
        if d["signal"] is not None:
            s = stamp(d["signal"], "signal")
            need(start <= s < close and s not in executions, s, "Дата или повтор сигнала")
            executions[s] = close
    if not dates:
        raise Issue("daily", "Нет подтвержденного перехода", "UNKNOWN")
    need(max(dates) == through, "through", "Нет последнего подтвержденного закрытия", "UNKNOWN")
    groups = {s: {} for s in executions}
    for r in path["lots"]:
        s, code = stamp(field(r, "signal"), "signal"), r["security_id"]
        need(s in groups and executions[s] == field(r, "date"), s, "Нет соответствующего исполнения")
        need(code not in groups[s], code, "Повтор ключа цели")
        groups[s][code] = r
    return dates, {s: snapshot(year, model, s, executions[s], groups[s]) for s in sorted(groups)}
