"""Публичные агрегаты R144 из единственного прохода по общему входу"""

import csv
import json
from math import fsum, isfinite, log1p
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import CONTROLS, POLICIES, TOL, _actions, _average, _effects, _legs
from release import Release


PUBLIC_TOTALS = ("B", "M")
HIDDEN_COMPARISON_FIELDS = (
    "cost_log_bp", "exposure_log_bp", "composition_log_bp",
    "turnover_gap_pp", "equity_gap_pp", "downside_gap_bp",
)
HIDDEN_LEVEL_FIELDS = ("turnover_pct", "equity_pct", "downside_bp", "loss_months", "loss_frequency_pct")
ZERO_CASES = ("mix_only", "control_only", "both")
SCOPE_KEYS = ("months", "ready", "mix_B", "H_B", "switches")
DELTA = log1p(0.005) / 12


def measure(rows, fee):
    scope = dict.fromkeys(SCOPE_KEYS, 0)
    effects = {policy: [] for policy in CONTROLS}
    zero_cases = {policy: dict.fromkeys(ZERO_CASES, 0) for policy in CONTROLS}
    same_action = dict.fromkeys(CONTROLS, True)
    direct_main = []
    for row in rows:
        actions = _actions(row)
        legs = _legs(row)
        mix = actions["mix"]
        scope["months"] += 1
        scope["ready"] += int(row["ready"])
        scope["mix_B"] += int(mix == "B")
        scope["H_B"] += int(actions["by_H"] == "B")
        scope["switches"] += int(mix != actions["by_H"])
        direct_main.append((int(mix == "B") - int(actions["by_H"] == "B")) * row["d"])
        for arm, current in legs.items():
            turn = row["points"][arm]["turnover"]
            if not isfinite(turn) or turn < 0 or abs(current.capital - (1 - fee * turn)) > TOL:
                raise ValueError("Комиссия и оборот")
        for policy in CONTROLS:
            comparison = actions[policy]
            effects[policy].append(_effects(legs[mix], legs[comparison]))
            same_action[policy] &= mix == comparison
            left_zero = legs[mix].share == 0
            right_zero = legs[comparison].share == 0
            zero_cases[policy]["mix_only"] += int(left_zero and not right_zero)
            zero_cases[policy]["control_only"] += int(right_zero and not left_zero)
            zero_cases[policy]["both"] += int(left_zero and right_zero)

    means = {policy: _average(items) for policy, items in effects.items()}
    if abs(means["by_H"]["total"] - fsum(direct_main) / scope["months"]) > TOL:
        raise ValueError("Главный разрыв не сходится с переключениями")
    return scope, effects, means, zero_cases, same_action


def summarize(rows, fee):
    scope, effects, means, zero_cases, identical = measure(rows, fee)
    release = Release(scope["months"])
    comparisons = {control: {"zero_equity_months": zero_cases[control]} for control in CONTROLS}
    for control in PUBLIC_TOTALS:
        total = release.mean([v["total"] for v in effects[control]], 10_000,
                             identical=identical[control])
        comparisons[control]["total_log_bp"] = total
        comparisons[control]["point_at_least_delta"] = (
            means[control]["total"] >= DELTA if total is not None else None
        )
    return public_report(dict(status="OK", scope=scope, comparisons=comparisons))


def public_report(result):
    """Формирует единый набор разрешенных полей для текста, JSON и CSV"""
    status = result["status"]
    if status != "OK":
        reasons = {
            "STOP": "Нарушена структура или сверка закрепленного входа",
            "UNKNOWN": "Недоступен закрепленный вход",
        }
        return dict(status=status, reason=reasons[status], scope=dict.fromkeys(SCOPE_KEYS))
    comparisons = {}
    for control in CONTROLS:
        source = result["comparisons"][control]
        total = source.get("total_log_bp") if control in PUBLIC_TOTALS else None
        comparisons[control] = dict(
            total_log_bp=total,
            point_at_least_delta=source.get("point_at_least_delta") if total is not None else None,
            **dict.fromkeys(HIDDEN_COMPARISON_FIELDS),
            zero_equity_months={key: source["zero_equity_months"][key] for key in ZERO_CASES},
        )
    return dict(
        status="OK", actual_execution="UNKNOWN", independent_result="UNKNOWN",
        scope={key: result["scope"][key] for key in SCOPE_KEYS},
        delta_log_bp=round(10_000 * DELTA, 6), comparisons=comparisons,
        levels={policy: dict.fromkeys(HIDDEN_LEVEL_FIELDS) for policy in POLICIES},
    )


def number(value, signed=False):
    if value is None:
        return "UNKNOWN"
    value = round(value, 3) or 0
    return (f"{value:+.3f}" if signed else f"{value:.3f}").replace(".", ",")


def section(result):
    if result["status"] != "OK":
        return f"# Состав, доля акций и издержки\n\n**{result['status']}** - {result['reason']}\n"

    scope, pairs = result["scope"], result["comparisons"]
    text = [
        "# Состав, доля акций и издержки при выборе структуры Келли",
        "",
        f"На {scope['months']} месячных переходах с первого сигнала 31 декабря 1996 года до оценки "
        f"28 июня 2019 года выбор бумаг допускался в {scope['ready']} случаях. Еще "
        f"{scope['months'] - scope['ready']} переходов были денежными и вошли в тот же знаменатель. "
        f"Смешанный прогноз выбрал B {scope['mix_B']} раз, прогноз H - {scope['H_B']} раз. "
        f"Решения различались в {scope['switches']} месяцах",
        "",
        "Все разовые сравнения начинаются с сохраненных позиций и кассы календарного Марковица M. "
        "Составы H и B взяты из двух готовых предложений, решение M соответствует собственной книге Марковица. "
        "В следующем месяце используется очередное сохраненное состояние M",
        "",
        "Капитал после затрат обозначим A, а долю акций в нем q. Изменение акционной части r "
        "взвешено по долям внутри акций. Тогда G = A(1 + qr), а разность чистого лог-роста "
        "равна разности ln A плюс разность ln(1 + qr). Для последнего слагаемого усредняются "
        "два порядка замены доли и состава. При пустой корзине ее r принимается равным r другой "
        "стороны, а при двух пустых корзинах берется ноль. Сумма вкладов сверена с чистым "
        "разрывом по каждому месяцу и в среднем. A уже учитывает списания",
        "",
        "| Контроль | Чистый разрыв, логарифмических б.п. в месяц | Пуста только смесь | Пуст только контроль | Обе пусты |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for control, item in pairs.items():
        total = item["total_log_bp"] if control in PUBLIC_TOTALS else None
        zero = item["zero_equity_months"]
        text.append(f"| {control} | {number(total, signed=True)} | "
                    f"{zero['mix_only']} | {zero['control_only']} | {zero['both']} |")
    text.extend([
        "",
        "Чистый разрыв показан в направлении смесь минус контроль. by_H обозначает выбор по "
        "прогнозу H, одиночные буквы - постоянные действия. Вклады состава, доли и издержек, "
        "а также уровни и разрывы вложений, потерь и оборота имеют статус UNKNOWN в открытой выдаче. "
        "Оборот включает покупки и продажи, потеря определяется как max(0, 1 − G)",
    ])
    if pairs["M"]["point_at_least_delta"] is False:
        text.extend(["", f"Разрыв относительно Марковица ниже порога {number(result['delta_log_bp'])} "
                     "логарифмического б.п. в месяц"])
    text.extend([
        "",
        "Это условное сравнение фиксированных месячных решений на данных разработки. "
        "Доли непрерывны, используется тариф 3 б.п. на сторону и условная доступность выручки "
        "в пределах месяца. Для сквозного счета переключения, независимой проверки и фактического "
        "исполнения вывод остается UNKNOWN",
    ])
    return "\n".join(text) + "\n"


def write(out, result):
    result = public_report(result)
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                     encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    if result["status"] != "OK":
        return
    specs = {"comparisons": ("control", result["comparisons"]),
             "levels": ("policy", result["levels"])}
    for name, (key, values) in specs.items():
        items = []
        for label, metrics in values.items():
            metrics = metrics.copy()
            zeros = metrics.pop("zero_equity_months", {})
            items.append({key: label,
                          **{k: "UNKNOWN" if v is None else v for k, v in metrics.items()},
                          **{f"zero_{k}": v for k, v in zeros.items()}})
        with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=tuple(items[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(items)


def main(root, out, data):
    out.mkdir()
    sys.path.insert(0, str(root / "research" / "hq_reviews"))
    try:
        from r144 import feed

        rows = tuple(feed.walk(data))
        if (len(rows), sum(row["ready"] for row in rows)) != (270, 205):
            raise ValueError("Границы строгой выборки")
        result = summarize(rows, feed.FEE)
    except FileNotFoundError:
        result = dict(status="UNKNOWN")
    except (ArithmeticError, KeyError, TypeError, ValueError, StopIteration, RuntimeError):
        result = dict(status="STOP")
    write(out, result)
    print(result["status"])
    return int(result["status"] != "OK")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py ROOT OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
