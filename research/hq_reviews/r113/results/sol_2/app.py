"""План и отдельное исполнение для собственного учебного счета TEST."""

import argparse
from fractions import Fraction
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import re


MODELS = ("H", "B", "M")
STEPS = range(72, 600)
FIELDS = ("step", "cash", "old", "marks", "claims")
ISSUE = re.compile(r"T[0-5][0-9]{2}")
CLAIM = re.compile(r"([0-5][0-9]{2})/[DS]/(T[0-5][0-9]{2})")
POSITION = re.compile(r"(T[0-5][0-9]{2})=([1-9][0-9]*)")
USD = re.compile(r"[0-9]+(?:\.[0-9]{1,6})?")


@lru_cache(maxsize=1)
def _engine():
    path = Path(__file__).resolve().parents[2] / "engine.py"
    spec = spec_from_file_location("r113_engine", path)
    if spec is None or spec.loader is None:
        raise ValueError("STOP не удалось загрузить engine.py")
    engine = module_from_spec(spec)
    spec.loader.exec_module(engine)
    return engine


def _request(t, model, execute):
    if type(t) is not int or t not in STEPS:
        raise ValueError("STOP шаг TEST должен быть целым от 72 до 599")
    if model not in MODELS:
        raise ValueError("STOP модель должна быть H, B или M")
    if type(execute) is not bool:
        raise ValueError("STOP execute должен быть bool")


def _amount(value, where, minimum):
    if value is None:
        raise ValueError(f"UNKNOWN отсутствует {where}")
    if type(value) is not int or value < minimum:
        raise ValueError(f"STOP для {where} требуется целое число не меньше {minimum}")


def _mapping(value, where):
    if value is None:
        raise ValueError(f"UNKNOWN отсутствует {where}")
    if not isinstance(value, dict):
        raise ValueError(f"STOP для {where} требуется словарь")
    return value


def _issue(key):
    if not isinstance(key, str) or ISSUE.fullmatch(key) is None:
        raise ValueError(f"STOP неизвестный ключ TEST {key!r}")


def _state(t, saved):
    saved = _mapping(saved, "состояние")
    for field in FIELDS:
        if field not in saved:
            raise ValueError(f"UNKNOWN неполное состояние, нет {field}")
    if saved.keys() != set(FIELDS):
        raise ValueError("STOP лишние поля состояния")
    step = saved["step"]
    _amount(step, "step", 0)
    if step != t - 1:
        raise ValueError(f"STOP конфликт шага, состояние {step}, требуется {t - 1}")
    _amount(saved["cash"], "cash", 0)

    old = _mapping(saved["old"], "old")
    marks = _mapping(saved["marks"], "marks")
    for key, quantity in old.items():
        _issue(key)
        _amount(quantity, f"old[{key}]", 1)
        _amount(marks.get(key), f"marks[{key}]", 1)
    if marks.keys() - old.keys():
        raise ValueError("STOP в marks есть ключи без позиции")

    claims = _mapping(saved["claims"], "claims")
    for key, amount in claims.items():
        match = CLAIM.fullmatch(key) if isinstance(key, str) else None
        if match is None:
            raise ValueError(f"STOP неверный ключ требования {key!r}, ожидается NNN/D/T000 или NNN/S/T000")
        if int(match[1]) != step:
            raise ValueError(f"STOP срок требования {key}, для подачи на шаге {t} нужен источник {step:03d}")
        _amount(amount, f"claims[{key}]", 1)


def _signal_marks(saved, signal):
    for key, mark in saved["marks"].items():
        current = signal["marks"].get(key)
        if current is None:
            raise ValueError(f"UNKNOWN нет сигнальной отметки {key}")
        if mark != current:
            raise ValueError(f"STOP отметка {key} в счете {mark} центов, на сигнале {current} центов")


def _explain(model, signal, hist, boosted, saved, ticket, condition):
    selected = list(ticket["selected"])
    ranks = {key: i for i, key in enumerate(selected, 1)}
    active = set(signal["active"])
    if model == "B":
        score = {key: str(boosted[key]) for key in selected}
    else:
        score = {key: str(Fraction(hist[key], 60)) for key in selected}

    facts = []
    for key, row in condition["problem"]["rows"].items():
        mark = row["mark"]
        old = row["old"]
        target = ticket["target"].get(key, 0)
        initial = row["sent"]
        conditional = condition["sell"].get(key, condition["allowed"].get(key, 0))
        if key not in active:
            why = "вне действующего списка"
        elif key not in ranks:
            why = "вне выбранной восьмерки"
        elif target == old:
            why = "остаток равен цели"
        elif target - old > initial:
            why = "покупка ограничена доступной кассой"
        else:
            why = "заявка к целевому остатку"
        if initial > conditional:
            safety = "покупки заблокированы" if condition["required"] is None else "покупка сокращена защитой"
            why += f", {safety}"
        facts.append(dict(
            key=key, active=key in active, rank=ranks.get(key), score_bp=score.get(key),
            mark_cents=mark, old=old, target=target, initial=initial,
            limit_cents=row["limit"], conditional=conditional, reason=why,
        ))
    return dict(
        ranking="B" if model == "B" else "H",
        candidate_count=len(active), claims_released=sum(saved["claims"].values()),
        initial_reserve=ticket["package"]["reserve"], guarantee=condition["risk"], rows=facts,
    )


def _transition(engine, t, model, saved, frame, execute):
    signal, _, _, hist, boosted = frame
    _signal_marks(saved, signal)
    ticket, condition = engine.plan(saved, signal, model)
    explanation = _explain(model, signal, hist, boosted, saved, ticket, condition)
    answer = dict(
        t=t, model=model, selected=list(ticket["selected"]), target=ticket["target"],
        opening=ticket["opening"], nav_before=ticket["nav_before"],
        initial={key: list(order) for key, order in ticket["package"]["orders"].items()},
        allowed=condition["allowed"], sell=condition["sell"], required=condition["required"],
        action=condition["action"], reserve=condition["reserve"], explanation=explanation,
    )
    if execute:
        later = engine.tape.outcome(t)
        next_state, ledger, orders = engine.apply(saved, signal, (ticket, condition), later)
        answer.update(next_state=next_state, ledger=ledger, orders=orders)
    return answer


def decide(t, model, state, *, execute=False):
    """Посчитать один план TEST и открыть исход только по явной команде."""
    _request(t, model, execute)
    _state(t, state)
    engine = _engine()
    return _transition(engine, t, model, state, engine.forecast(t), execute)


def _cash(text):
    if text is None:
        raise ValueError("UNKNOWN укажи --cash-usd или --state")
    if USD.fullmatch(text) is None:
        raise ValueError("STOP --cash-usd требует неотрицательную сумму с точностью до 6 знаков после точки")
    whole, _, fraction = text.partition(".")
    return int(whole) * 1_000_000 + int(fraction.ljust(6, "0"))


def _positions(arguments):
    result = {}
    for arg in arguments:
        match = POSITION.fullmatch(arg)
        if match is None:
            key, _, _ = arg.partition("=")
            _issue(key)
            raise ValueError(f"STOP позиция {arg!r}, требуется KEY=положительное целое количество")
        key, raw = match.groups()
        if key in result:
            raise ValueError(f"STOP повтор позиции {key}")
        result[key] = int(raw)
    return result


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"STOP повтор ключа JSON {key}")
        result[key] = value
    return result


def _invalid_constant(raw):
    raise ValueError(f"STOP недопустимое число JSON {raw}")


def load_state(path):
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise ValueError("UNKNOWN файл состояния отсутствует") from error
    except (OSError, UnicodeError) as error:
        raise ValueError("STOP не удалось прочитать файл состояния UTF-8") from error
    try:
        data = json.loads(raw, object_pairs_hook=_object, parse_constant=_invalid_constant)
    except json.JSONDecodeError as error:
        raise ValueError(f"STOP неверный JSON состояния, строка {error.lineno}") from error
    if isinstance(data, dict) and "next_state" in data and not (data.keys() & set(FIELDS)):
        saved = _mapping(data["next_state"], "next_state")
        if "t" in data and (type(data["t"]) is not int or data["t"] != saved.get("step")):
            raise ValueError("STOP конфликт шага отчета и next_state")
        return saved
    return data


def _manual(t, model, raw_cash, positions, execute):
    _request(t, model, execute)
    cash = _cash(raw_cash)
    old = _positions(positions)
    engine = _engine()
    frame = engine.forecast(t)
    marks = frame[0]["marks"]
    saved = dict(step=t - 1, cash=cash, old=old, marks={key: marks.get(key) for key in old}, claims={})
    _state(t, saved)
    return _transition(engine, t, model, saved, frame, execute)


def _scaled(value, places):
    if value is None:
        return "н/д"
    whole, fraction = divmod(abs(value), 10 ** places)
    sign = "-" if value < 0 else ""
    grouped = f"{whole:,}".replace(",", " ")
    return f"{sign}{grouped},{fraction:0{places}d}"


def _row_report(row):
    return (
        f"{row['key']} {row['rank'] or '-':>4} {row['old']:>6} {row['target']:>6} {row['initial']:>+7} "
        f"{row['conditional']:>+8} {_scaled(row['mark_cents'], 2):>9} "
        f"{_scaled(row['limit_cents'], 2):>9}  {row['reason']}"
    )


def render(answer):
    reason = {"FULL": "исходные заявки проходят защиту", "CUT": "часть покупок сокращена",
              "STOP": "80% по акциям и 10% на выпуск не гарантированы при бюджете одной продажи"}
    detail = answer["explanation"]
    forecast = "четыре дерева по прошлому TEST" if detail["ranking"] == "B" else "среднее 60 ценовых изменений"
    lines = [
        f"TEST | шаг {answer['t']} | модель {answer['model']}",
        f"Оценка до подачи {_scaled(answer['nav_before'], 6)} USD, доступно {_scaled(answer['opening'], 6)} USD",
        f"Требования прошлого шага переведены в кассу на {_scaled(detail['claims_released'], 6)} USD",
        f"Ранг {detail['ranking']} среди {detail['candidate_count']} выпусков, 8 лучших, метод - {forecast}",
        "Ключи по рангу, оценки в б.п. " + ", ".join(
            f"{row['key']} {row['score_bp']}"
            for row in sorted((row for row in detail["rows"] if row["rank"] is not None), key=lambda row: row["rank"])
        ),
        f"{answer['action']} - {reason[answer['action']]}",
        f"Резерв покупок {_scaled(detail['initial_reserve'], 6)} USD до защиты, "
        f"{_scaled(answer['reserve'], 6)} USD после защиты",
        "Лимит покупки равен отметке плюс целая часть 0,1% цены в центах, лимит продажи с вычетом той же величины",
        "Ключ  Ранг   Было   Цель  Заявка  Условно   Отметка     Лимит  Основание, цены в USD",
        *(_row_report(row) for row in detail["rows"]),
    ]
    if answer["required"] is None:
        lines.append("Покупки заблокированы, исходные продажи сохраняются")
    elif answer["required"]:
        lines.append("Покупки возможны после полного исполнения продаж " + ", ".join(answer["required"]))
    else:
        lines.append("Подтверждение продаж для подачи покупок не требуется")
    guarantee = detail["guarantee"]
    if guarantee is not None:
        lines.append("Нижние запасы по 80% и 10%, в USD "
                     f"{_scaled(guarantee['s80'], 7)} и {_scaled(guarantee['s10'], 7)}")
    if "ledger" not in answer:
        return "\n".join(lines) + "\n"

    ledger, next_state = answer["ledger"], answer["next_state"]
    gate = ledger["gate"]
    gate_reason = {"ADMITTED": "условия подачи покупок выполнены",
                   "SALE_FAILED": "обязательная продажа не исполнилась полностью",
                   "NO_GUARANTEE": "покупки заблокированы условием защиты"}
    lines.extend(["", f"{gate} - {gate_reason[gate]}",
                  f"Подано строк {ledger['orders']}, исполнено {ledger['fills']}",
                  "Ключ    Подано  Исполнено   Оферта USD   Остаток  Итог"])
    for row in answer["orders"]:
        if row["sent"] or row["initial"]:
            if row["filled"]:
                outcome = "исполнено"
            elif row["sent"]:
                outcome = "UNKNOWN оферта" if row["price"] is None else "отказ по цене, вне лимита"
            else:
                outcome = "покупка не подана"
            lines.append(f"{row['key']}  {row['sent']:>+7} {row['filled']:>+10} "
                         f"{_scaled(row['price'], 2):>12} {row['after']:>9}  {outcome}")
    lines.append(
        f"Покупки списаны на {_scaled(ledger['paid'], 6)} USD, "
        f"выручка к расчету {_scaled(ledger['sales'], 6)} USD, права {_scaled(ledger['earned'], 6)} USD"
    )
    lines.append(
        f"Счет шага {next_state['step']}, свободно {_scaled(next_state['cash'], 6)} USD, "
        f"к расчету на следующем шаге {_scaled(ledger['claims'], 6)} USD, NAV {_scaled(ledger['nav_after'], 6)} USD"
    )
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--step", required=True, type=int)
    parser.add_argument("--model", required=True)
    parser.add_argument("--cash-usd", help="свободная касса TEST в USD")
    parser.add_argument("--position", action="append", default=[], metavar="KEY=QTY")
    parser.add_argument("--state", type=Path, help="входной счет или JSON с next_state")
    parser.add_argument("--execute", action="store_true", help="применить вымышленный исход к готовому плану")
    parser.add_argument("--json", action="store_true", help="машинная запись")
    args = parser.parse_args()
    try:
        if args.state is not None:
            if args.cash_usd is not None or args.position:
                raise ValueError("STOP --state используется отдельно от --cash-usd и --position")
            answer = decide(args.step, args.model, load_state(args.state), execute=args.execute)
        else:
            answer = _manual(args.step, args.model, args.cash_usd, args.position, args.execute)
    except ValueError as error:
        reason = str(error)
        status = "UNKNOWN" if reason.startswith("UNKNOWN ") else "STOP"
        if args.json:
            print(json.dumps(dict(status=status, reason=reason), ensure_ascii=False))
        else:
            print(reason if reason.startswith(status + " ") else f"{status} {reason}")
        return 2
    print(json.dumps(answer, ensure_ascii=False, indent=2) if args.json else render(answer),
          end="\n" if args.json else "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
