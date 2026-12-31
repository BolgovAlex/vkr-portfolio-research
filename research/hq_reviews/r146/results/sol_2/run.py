"""Сводки по наблюдаемому закрытию R146"""

from collections import Counter
from copy import deepcopy
import csv
from fractions import Fraction as Q
import json
from math import fsum, log
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import EPS, FEE, ZERO, _case, _log_gap, _stock
from release import Release


BOOKS = ("H", "B", "M")
STATES = ("FULL", "CUT", "STOP")
WINDOWS = ("ALL", "READY")
BASES = ("cap", "wipe")
OLD_FEE = Q(3, 10_000)
UNITS = dict(log_change_bp=10_000, downside_change_bp=10_000, stock_change_pp=100,
             simple_change_bp=10_000, equity_pnl_bp=10_000, cost_pnl_bp=10_000)


def _pair(guard, base, plan, ref, movement):
    change = guard.factor - base.factor
    equity = (plan["scale"] - ref["scale"]) * (movement if movement is not None else ZERO)
    cost = ref["cost"] - plan["cost"]
    if equity + cost != change:
        raise ValueError("Разложение простой доходности")
    return dict(log_change_bp=_log_gap(guard, base),
                downside_change_bp=max(ZERO, 1 - guard.factor) - max(ZERO, 1 - base.factor),
                stock_change_pp=plan["stock"] - ref["stock"],
                simple_change_bp=change, equity_pnl_bp=equity, cost_pnl_bp=cost)


def _previous_basis(row, stock, case):
    if stock.movement is None:
        return None
    turn = row["e"] + sum((abs(goal - held) for goal, held in zip(row["x"], row["c"], strict=True)), ZERO)
    raw = 1 - OLD_FEE * turn + stock.movement
    if raw <= 0:
        raise ValueError("Исходное закрытие")
    previous = dict(raw_log=log(float(raw)), raw_stock=stock.initial, raw_turn=turn,
                    raw_downside=max(ZERO, 1 - raw), proxy_log=0.0, proxy_downside=ZERO,
                    proxy_stock=ZERO)
    if case.wipe is not None:
        # Та же заданная цель wipe при старой ставке только как опора выпуска
        wipe = row["wipe"]
        saved = (FEE - OLD_FEE) * (wipe["buys"] + wipe["sells"])
        factor = case.wipe.factor + saved
        previous["proxy_log"] = log(float(factor)) - previous["raw_log"]
        previous["proxy_downside"] = max(ZERO, 1 - factor) - previous["raw_downside"]
        previous["proxy_stock"] = wipe["stock"] - stock.initial
    return previous


def measure(row, growth):
    guard_stop = row["status"] == "STOP"
    stock = None if guard_stop else _stock(row)
    case = _case(row, stock)
    admitted = {key: not guard_stop and row[key] is not None for key in BASES}
    outside, flags = case.outside, None
    pairs = dict.fromkeys(BASES)
    if case.guard is not None:
        due = case.due_deficit > EPS
        liquidation = case.exit_deficit > EPS
        if not outside and (due or liquidation):
            raise ValueError("Недостача внутри заданного сценария")
        radius = case.guard.radius
        # Возможный эффект одного округления исходных r к ближайшему binary64
        near = radius > 0 and (abs(case.due_deficit - EPS) <= radius or
                               abs(case.exit_deficit - EPS) <= (1 - FEE) * radius)
        flags = dict(outside=outside, due=due, liquidation=liquidation, any=due or liquidation,
                     both=due and liquidation, rounding_near=near, rounding_over_eps=radius > EPS)
        for key in ("guard", *BASES):
            close = getattr(case, key)
            if close is not None and abs(float(close.factor) - growth(row[key], row)) > float(EPS):
                raise ValueError("Сверка с общим закрытием")
        for key in BASES:
            base = getattr(case, key)
            if base is not None:
                pairs[key] = _pair(case.guard, base, row["guard"], row[key], stock.movement)

    return dict(day=row["day"], end=row["end"], ready=row["ready"], status=row["status"],
                blocked={key: row[key] is None for key in BASES}, admitted=admitted,
                pairs=pairs, flags=flags, positive=bool(row["guard"] and row["guard"]["stock"]),
                prior=None if stock is None else _previous_basis(row, stock, case))


def _prior_vectors(books):
    yield [1] * len(books["H"])
    for rows in books.values():
        for key in ("raw_log", "raw_stock", "raw_turn", "raw_downside",
                    "proxy_log", "proxy_downside", "proxy_stock"):
            yield [row["prior"][key] if row["prior"] else ZERO for row in rows]
        for year in dict.fromkeys(str(row["end"])[:4] for row in rows):
            yield [row["prior"]["raw_log"] if row["prior"] and str(row["end"])[:4] == year else ZERO
                   for row in rows]


def _sample(rows, scope):
    return [scope == "ALL" or row["ready"] for row in rows]


def _compare(rows, take, control):
    selected = [row for row, keep in zip(rows, take, strict=True) if keep]
    admitted = sum(row["admitted"][control] for row in selected)
    paired = sum(row["pairs"][control] is not None for row in selected)
    counts = dict(months=len(selected), guard_stop=sum(row["status"] == "STOP" for row in selected),
                  control_stop=sum(row["blocked"][control] for row in selected),
                  refused=len(selected) - admitted, admitted=admitted,
                  paired=paired, unknown_close=admitted - paired)
    vectors = {
        key: [row["pairs"][control][key] if keep and row["pairs"][control] is not None else ZERO
              for row, keep in zip(rows, take, strict=True)]
        for key in UNITS
    }
    if abs(fsum(vectors["simple_change_bp"]) - fsum(vectors["equity_pnl_bp"])
           - fsum(vectors["cost_pnl_bp"])) > float(EPS) * max(1, paired):
        raise ValueError("Сверка средних вкладов")
    return counts, vectors


def _scenario(rows, take):
    selected = [row for row, keep in zip(rows, take, strict=True) if keep]
    counts = Counter(row["status"] for row in selected)
    observed = [row for row in selected if row["flags"] is not None]
    flags = [row["flags"] for row in observed]
    outside = [out for out in flags if out["outside"]]
    return dict(
        months=len(selected), full=counts["FULL"], cut=counts["CUT"], stop=counts["STOP"],
        evaluated=len(observed), unknown_close=len(selected) - counts["STOP"] - len(observed),
        with_stock=sum(row["positive"] for row in observed), outside=len(outside),
        due=sum(out["due"] for out in flags), liquidation=sum(out["liquidation"] for out in flags),
        both=sum(out["both"] for out in flags), any=sum(out["any"] for out in flags),
        outside_due=sum(out["due"] for out in outside),
        outside_liquidation=sum(out["liquidation"] for out in outside),
        outside_any=sum(out["any"] for out in outside),
        rounding_near=sum(out["rounding_near"] for out in flags),
        rounding_over_eps=sum(out["rounding_over_eps"] for out in flags),
    )


def publish(books):
    eligible = [i for i, row in enumerate(books["H"]) if row["ready"]]
    release = Release(len(books["H"]), _prior_vectors(books), eligible)
    samples = {(book, scope): _sample(books[book], scope) for book in BOOKS for scope in WINDOWS}
    cells = {(book, scope, control): _compare(books[book], take, control)
             for (book, scope), take in samples.items() for control in BASES}
    numbers = {key: dict.fromkeys(UNITS) for key in cells}

    for metric in ("log_change_bp", "downside_change_bp"):
        for cell, (counts, series) in cells.items():
            if not counts["unknown_close"]:
                numbers[cell][metric] = release.mean(series[metric], counts["paired"], UNITS[metric])

    components = ("simple_change_bp", "equity_pnl_bp", "cost_pnl_bp")
    for cell, (counts, series) in cells.items():
        if counts["unknown_close"]:
            continue
        trial = deepcopy(release)
        proposed = {key: trial.mean(series[key], counts["paired"], UNITS[key]) for key in components}
        if all(value is not None for value in proposed.values()):
            numbers[cell].update(proposed)
            release = trial

    comparisons = {}
    for cell, (counts, series) in cells.items():
        means = numbers[cell]
        if not counts["unknown_close"]:
            means["stock_change_pp"] = release.mean(series["stock_change_pp"], counts["paired"], 100)
        status = "OK" if means["log_change_bp"] is not None else "UNKNOWN"
        comparisons[cell] = dict(**counts, status=status, means=means)
    return {
        book: {
            scope: dict(scenario=_scenario(books[book], samples[book, scope]),
                        comparisons={base: comparisons[book, scope, base] for base in BASES})
            for scope in WINDOWS
        }
        for book in BOOKS
    }


def summarize(rows, scope, growth):
    books = {book: [] for book in BOOKS}
    for row in rows:
        books[row["book"]].append(measure(row, growth))
    calendar = [(row["day"], row["end"], row["ready"]) for row in books["H"]]
    for book, data in books.items():
        if [(row["day"], row["end"], row["ready"]) for row in data] != calendar:
            raise ValueError("Несопоставимые календари")
        if Counter(item["status"] for item in data) != +Counter(scope[book]):
            raise ValueError("Счетчики допуска")
    if len({day for day, _, _ in calendar}) != 270 or len(calendar) != 270 or sum(
        ready for _, _, ready in calendar
    ) != 205:
        raise ValueError("Границы строгой выборки")
    return dict(status="OK", annual_var="UNKNOWN", scope=scope, books=publish(books))


def figure(value, digits=3, signed=False):
    if value is None:
        return "UNKNOWN"
    rounded = round(value, digits) or 0
    return (f"{rounded:+.{digits}f}" if signed else f"{rounded:.{digits}f}").replace(".", ",")


def section(result):
    if result["status"] != "OK":
        return f"# Цена защиты в первый месяц\n\n**{result['status']}** - {result['reason']}\n"

    text = [
        "# Цена защиты в первый месяц",
        "",
        "На 270 месячных переходах США по каждой книге защищенный план сравнивается "
        "с обычным пакетом после комиссии и лимитов (cap) и с защитой от полного "
        "обнуления акций (wipe). Все три пакета берутся с одного исходного состояния. "
        "Срез READY включает 205 сигналов с допуском выбора бумаг. Для среднего нужны "
        "оба допустимых пакета и наблюдаемое закрытие. Отказы учитываются отдельно",
        "",
        "| Книга | Срез | Контроль | Пар | Отказов | Лог-рост, б.п. | Потеря, б.п. | Вложения, п.п. | Простая доходность, б.п. | Вклад акций, б.п. | Вклад расходов, б.п. |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book, windows in result["books"].items():
        for scope, window in windows.items():
            for control, item in window["comparisons"].items():
                cells = " | ".join(figure(item["means"][metric], signed=True) for metric in UNITS)
                text.append(f"| {book} | {scope} | {control} | {item['paired']} | {item['refused']} | {cells} |")
    h = result["books"]["H"]["ALL"]["comparisons"]
    cap, wipe = h["cap"]["means"], h["wipe"]["means"]
    key = ("log_change_bp", "downside_change_bp")
    if all(cap[field] is not None and wipe[field] is not None for field in key):
        text.extend([
            "",
            f"У H относительно обычного пакета средний лог-рост изменился на "
            f"{figure(cap['log_change_bp'], signed=True)} логарифмического б.п. за месяц, "
            f"а средняя потеря - на {figure(cap['downside_change_bp'], signed=True)} простого б.п. "
            f"Относительно полной защиты лог-разрыв составил {figure(wipe['log_change_bp'], signed=True)} "
            f"логарифмического б.п. при изменении средней потери на "
            f"{figure(wipe['downside_change_bp'], signed=True)} простого б.п.",
        ])
        if cap["simple_change_bp"] is not None:
            text[-1] += (
                f" В простой доходности H против обычного пакета вклад акций равен "
                f"{figure(cap['equity_pnl_bp'], signed=True)}, текущих расходов - "
                f"{figure(cap['cost_pnl_bp'], signed=True)} простого б.п."
            )
        text[-1] = text[-1].removesuffix(".")
    text.extend([
        "",
        "Разности даны в направлении guard минус контроль. Потеря равна max(0, 1 − G). "
        "Вложения отнесены к входящему капиталу. При изменениях бумаг rᵢ разность "
        "простых доходностей равна Σ(Xguardᵢ − Xcontrolᵢ)rᵢ плюс экономия текущих "
        "расходов, то есть расходы контроля минус расходы защиты. Следующая ликвидация "
        "учитывается только в проверке возможности выхода",
        "",
        "| Книга | Срез | Оценено | STOP | Держали акции | Вне сценария | Нарушен D₁ | Нарушен D₂ | Нарушено хотя бы одно условие вне сценария |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for book, windows in result["books"].items():
        for scope, window in windows.items():
            s = window["scenario"]
            text.append(f"| {book} | {scope} | {s['evaluated']} | {s['stop']} | {s['with_stock']} | "
                        f"{s['outside']} | {s['due']} | {s['liquidation']} | {s['outside_any']} |")
    totals = [windows["ALL"]["scenario"] for windows in result["books"].values()]
    if all(not item["outside"] and not item["any"] and not item["unknown_close"] for item in totals):
        eligible = sum(item["with_stock"] for item in totals)
        observed = sum(item["evaluated"] for item in totals)
        text.extend([
            "",
            f"В {eligible} наблюдениях с акциями из {observed} оценок по трем книгам выходов "
            "за границу сценария не было. Недостач по обоим срокам не обнаружено. "
            "Три книги на одной дате относятся к одному месяцу",
        ])
    if all(not item["rounding_near"] and not item["rounding_over_eps"] for item in totals):
        text.extend([
            "",
            "Во всех оценках граница одного округления входа укладывается в порог "
            "классификации недостачи, и по этой границе ни одно сравнение не меняет сторону порога",
        ])
    text.extend([
        "",
        "Вне сценария означает, что больше одной удерживаемой бумаги упало строго более чем "
        "на 25%. На уровне ровно −25% такое падение еще допустимо. При остатке кассы b "
        "и стоимости акций S ближайшее обязательство проверяется по b + S, остальные - "
        "по b + (1 − z)S, где z = 10 б.п. Обе недостачи сравниваются с порогом 10⁻¹⁰ "
        "в долях входящего счета",
        "",
        "Исходные изменения используются с их сохраненной точностью. Сравнения выполняются "
        "на точных рациональных представлениях. Возможный эффект одного округления исходного "
        "float оценивается суммой стоимостей позиций, умноженных на половину шага binary64 "
        "их изменений. Это граница арифметики по выданному входу",
        "",
        "Пример. Если b = 60%, S = 20% и оба требования равны 80%, первое обязательство "
        "выполнено ровно в срок. После продажи с затратами 10 б.п. останется 79,98% "
        "капитала, поэтому недостача для следующих сроков составит 2 б.п.",
        "",
        "UNKNOWN отмечает отсутствующую или подавленную оценку. Разовые пробы подтверждают "
        "только результат на следующем закрытии в заданной модели. Годовой VaR остается UNKNOWN",
    ])
    return "\n".join(text) + "\n"


def _csv(out, records):
    with out.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: "UNKNOWN" if value is None else value for key, value in row.items()}
                         for row in records)


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                     encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    if result["status"] != "OK":
        return
    comparisons, scenarios = [], []
    for book, windows in result["books"].items():
        for scope, window in windows.items():
            base_fields = dict(book=book, scope=scope)
            scenarios.append(dict(**base_fields, **window["scenario"]))
            for name, pair in window["comparisons"].items():
                values = pair.copy()
                numbers = values.pop("means")
                comparisons.append(dict(**base_fields, control=name, **values, **numbers))
    _csv(out / "comparisons.csv", comparisons)
    _csv(out / "scenario.csv", scenarios)


def main(root, out, data):
    out.mkdir()
    sys.path.insert(0, str(root / "research" / "hq_reviews"))
    scope = {book: dict.fromkeys(STATES) for book in BOOKS}
    try:
        from r146 import feed

        rows = tuple(feed.walk(data))
        scope = feed.scope(rows)
        report = summarize(rows, scope, feed.growth)
    except FileNotFoundError:
        report = dict(status="UNKNOWN", scope=scope, reason="Недоступен закрепленный вход")
    except (ArithmeticError, KeyError, TypeError, ValueError, StopIteration, RuntimeError):
        report = dict(status="STOP", scope=scope,
                      reason="Нарушена структура, оценка закрытия или граница сценария")
    write(out, report)
    print(report["status"])
    return int(report["status"] != "OK")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py ROOT OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
