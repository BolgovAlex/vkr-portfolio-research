from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r203 import feed


FEE_BP = 3
BP_DENOMINATOR = 10_000
MODEL = "MODEL"
SCENARIO = "PLAN_CLOSE_3"


def _sign(amount):
    return "NEG" if amount < 0 else "POS" if amount > 0 else "ZERO"


def _signs(constant, coeff):
    signs = {_sign(constant)}
    if any(value < 0 for value in coeff.values()):
        signs.add("NEG")
    if any(value > 0 for value in coeff.values()):
        signs.add("POS")
    if "NEG" in signs and "POS" in signs:
        signs.add("ZERO")
    return signs


def _form(constant, coeff):
    coeff = {key: value for key, value in sorted(coeff.items()) if value}
    signs = _signs(constant, coeff)
    return {
        "constant": constant, "coeff": coeff, "exact": constant if not coeff else None,
        "sign": next(iter(signs)) if len(signs) == 1 else feed.UNKNOWN,
    }


def _comparison(change, loss):
    loss_signs = _signs(loss["constant"], loss["coeff"])
    relative_signs = {{"POS": "NEG", "NEG": "POS", "ZERO": "ZERO"}[s] for s in loss_signs}
    compared = _sign(change)
    differs = "YES" if compared not in relative_signs else "NO" if len(relative_signs) == 1 else feed.UNKNOWN
    opposite = {"POS": "NEG", "NEG": "POS"}.get(compared)
    strict = "NO" if opposite not in relative_signs else "YES" if len(relative_signs) == 1 else feed.UNKNOWN
    return next(iter(relative_signs)) if len(relative_signs) == 1 else feed.UNKNOWN, differs, strict


def _account(c):
    start, final = c["start"], c["final"]
    feed.require(type(start) is int and start >= 0 and type(final) is int, "капитал")
    days = c["days"]
    feed.require(
        c["signal"] < c["execution"] <= c["end"] and bool(days)
        and days[0]["date"] == c["execution"] and days[-1]["date"] == c["end"],
        "даты учета",
    )
    previous_date, nav = c["signal"], start
    price_change = earned = fees = 0
    phases = Counter()
    for day in days:
        date = day["date"]
        phase = SCENARIO if date >= feed.FIRST_SCENARIO else MODEL
        feed.require(previous_date < date and day["phase"] == phase, "дата или фаза проводки")
        move, income, fee, after = (day[k] for k in ("price_change", "earned", "fee", "nav"))
        feed.require(all(type(v) is int for v in (move, income, fee, after)) and fee >= 0, "проводка")
        feed.require(nav + move + income - fee == after, "баланс NAV")
        price_change += move
        earned += income
        fees += fee
        phases[phase] += 1
        previous_date, nav = date, after
    expected_phase = SCENARIO if phases[SCENARIO] else MODEL
    feed.require(nav == final and c["phase"] == expected_phase, "конец учета")
    return price_change, earned, fees, dict(phases)


def _execution(rows, fees):
    value_change = filled_signal = paid_fees = 0
    for row in rows:
        n, sent, q = (row[k] for k in ("n", "sent", "q"))
        price, limit, m, fee, v = (row[k] for k in ("price", "limit", "m", "fee", "v"))
        feed.require(
            all(type(value) is int for value in (n, sent, q, m, fee)) and m > 0 and fee >= 0
            and min(0, n) <= sent <= max(0, n) and min(0, sent) <= q <= max(0, sent),
            "цена или количество",
        )
        feed.require(v is None or (type(v) is int and v > 0), "отметка")
        feed.require(
            (type(limit) is int and limit > 0) if sent else limit is None, "лимит"
        )
        if q:
            feed.require(
                type(price) is int and price > 0 and q * (price - limit) <= 0
                and fee * BP_DENOMINATOR == abs(q) * price * FEE_BP,
                "цена или комиссия исполнения",
            )
            filled_signal += q * m
            value_change += q * price
            paid_fees += fee
        else:
            feed.require(price is None and fee == 0, "ответ без исполнения")
    feed.require(paid_fees == fees, "сверка комиссии")
    filled_cost = value_change + paid_fees
    return filled_cost - filled_signal, filled_signal, filled_cost


def _reprice(end, rows, changes):
    constant, coeff = 0, {}
    for row, shares in zip(rows, changes, strict=True):
        if not shares:
            continue
        constant -= shares * row["m"]
        if row["v"] is None:
            coeff[f"{end}/{row['security']}"] = shares
        else:
            constant += shares * row["v"]
    return _form(constant, coeff)


def _rate(value, capital):
    return str(feed.bp(value, capital)) if value is not None and capital else None


def bridge(c):
    """Связь архивного NAV и ценового ориентира одного решения"""
    price_change, earned, fees, day_phases = _account(c)
    rows = tuple(feed.lines(c))
    execution, filled_signal, filled_cost = _execution(rows, fees)
    cut = _reprice(c["end"], rows, (r["n"] - r["sent"] for r in rows))
    rejected = _reprice(c["end"], rows, (r["sent"] - r["q"] for r in rows))
    coeff = Counter(cut["coeff"])
    coeff.update(rejected["coeff"])
    loss = _form(execution + cut["constant"] + rejected["constant"], coeff)
    start, final = c["start"], c["final"]
    reference = _form(final + loss["constant"], loss["coeff"])
    change = final - start
    relative_sign, difference, strict = _comparison(change, loss)
    return {
        "book": c["book"], "signal": c["signal"], "executed_on": c["execution"], "end": c["end"],
        "phase": c["phase"], "days_by_phase": day_phases, "status": feed.PASS if not loss["coeff"] else feed.UNKNOWN,
        "start": start, "reserve": c["reserve"], "slack": c["slack"], "final": final,
        "price_change": price_change, "earned": earned, "fees": fees,
        "change": change, "change_bp": _rate(change, start), "change_sign": _sign(change),
        "filled_signal_value": filled_signal, "filled_cost_with_fees": filled_cost,
        "execution": execution, "execution_bp": _rate(execution, start),
        "cut": cut, "rejected": rejected, "loss": loss, "loss_bp": _rate(loss["exact"], start),
        "reference": reference, "relative_sign": relative_sign,
        "sign_difference": difference, "strict_opposition": strict,
        "security_lines": len(rows),
        "quantity_gaps": sum(r["n"] != r["q"] for r in rows),
    }


def _number(value, places, divisor=1):
    exact = Fraction(value) / divisor
    value = Decimal(exact.numerator) / Decimal(exact.denominator)
    formatted = f"{value:,.{places}f}".rstrip("0").rstrip(".")
    return formatted.replace(",", " ").replace(".", ",")


def _money(amount):
    return _number(amount, 6, feed.USD) + " USD"


def _shown_rate(value):
    return f"{_number(value, 3)} б.п." if value is not None else "ставка UNKNOWN"


def _shown_form(form):
    if form["exact"] is not None:
        return _money(form["exact"])
    text = _money(form["constant"])
    for key, shares in form["coeff"].items():
        operator = "+" if shares > 0 else "-"
        text += f" {operator} {abs(shares)} × v[{key}]"
    return f"{text} (v в USD, {form['sign']})"


def render(result, book, signal):
    """Ведомость по книге и дате сигнала из готового результата"""
    r = result["cases"].get(f"{book}/{signal}")
    if r is None:
        return feed.UNKNOWN
    return "\n".join((
        f"{book}, сигнал {signal} - начальный NAV {_money(r['start'])}, "
        f"резерв покупок {_money(r['reserve'])}, остаток после резерва {_money(r['slack'])}",
        f"{r['executed_on']} - чистый номинал исполнений по ценам сигнала {_money(r['filled_signal_value'])}, "
        f"по ценам исполнения с комиссией {_money(r['filled_cost_with_fees'])}",
        f"Расход исполнения {_money(r['execution'])} ({_shown_rate(r['execution_bp'])})",
        f"{r['end']} - конечный NAV {_money(r['final'])}, изменение счета {_money(r['change'])} "
        f"({_shown_rate(r['change_bp'])})",
        f"Переоценка {_money(r['price_change'])}, начислено {_money(r['earned'])}, "
        f"комиссии {_money(r['fees'])}",
        f"Вклад сокращения до подачи {_shown_form(r['cut'])}, вклад недоисполнения {_shown_form(r['rejected'])}",
        f"Потеря к ориентиру {_shown_form(r['loss'])} ({_shown_rate(r['loss_bp'])}), "
        f"условный капитал {_shown_form(r['reference'])}",
        f"Дневные оценки MODEL {r['days_by_phase'].get(MODEL, 0)}, "
        f"PLAN_CLOSE_3 {r['days_by_phase'].get(SCENARIO, 0)}",
    ))


def _counts(rows):
    return {
        "decisions": len(rows),
        "security_lines": sum(r["security_lines"] for r in rows),
        "daily_marks": sum(sum(r["days_by_phase"].values()) for r in rows),
        "quantity_gaps": sum(r["quantity_gaps"] for r in rows),
        "missing_gap_marks": sum(len(r["loss"]["coeff"]) for r in rows),
        "exact_loss": sum(r["loss"]["exact"] is not None for r in rows),
        "sign_difference": {s: sum(r["sign_difference"] == s for r in rows) for s in ("YES", "NO", feed.UNKNOWN)},
        "strict_opposition": {s: sum(r["strict_opposition"] == s for r in rows) for s in ("YES", "NO", feed.UNKNOWN)},
    }


def study():
    cases, by_book, by_phase = {}, defaultdict(list), defaultdict(list)
    for c in feed.cases():
        result = bridge(c)
        cases[c["id"]] = result
        by_book[c["book"]].append(result)
        by_phase[c["phase"]].append(result)
    return {
        "cases": cases,
        "summary": {
            "all": _counts(list(cases.values())),
            "by_book": {book: _counts(rows) for book, rows in sorted(by_book.items())},
            "by_phase": {phase: _counts(rows) for phase, rows in sorted(by_phase.items())},
        },
    }
