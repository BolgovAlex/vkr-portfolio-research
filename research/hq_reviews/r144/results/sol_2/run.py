"""Публичные агрегаты R144 из единственного прохода по общему входу"""

import csv
import json
from math import fsum, isfinite, log1p
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import CONTROLS, POLICIES, TOL, _actions, _average, _effects, _legs
from release import MIN_MONTHS, Release


EFFECT_COLUMNS = dict(cost="cost_log_bp", exposure="exposure_log_bp",
                      composition="composition_log_bp")
LEVEL_COLUMNS = dict(turnover_pct=100, equity_pct=100, downside_bp=10_000)
GAP_COLUMNS = dict(turnover_pct="turnover_gap_pp", equity_pct="equity_gap_pp",
                   downside_bp="downside_gap_bp")
SCOPE_KEYS = ("months", "ready", "mix_B", "H_B", "switches")
DELTA = log1p(0.005) / 12


def measure(rows, fee):
    scope = dict.fromkeys(SCOPE_KEYS, 0)
    levels = {policy: {k: [] for k in (*LEVEL_COLUMNS, "loss")} for policy in POLICIES}
    effects = {policy: [] for policy in CONTROLS}
    zero_cases = {policy: dict(mix_only=0, control_only=0, both=0) for policy in CONTROLS}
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
        for policy, arm in actions.items():
            current = legs[arm]
            turn = row["points"][arm]["turnover"]
            if not isfinite(turn) or turn < 0 or abs(current.capital - (1 - fee * turn)) > TOL:
                raise ValueError("Комиссия и оборот")
            levels[policy]["turnover_pct"].append(turn)
            levels[policy]["equity_pct"].append(current.share)
            levels[policy]["downside_bp"].append(current.downside)
            levels[policy]["loss"].append(current.factor < 1)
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
    return scope, levels, effects, means, zero_cases, same_action


def summarize(rows, fee):
    scope, levels, effects, means, zero_cases, identical = measure(rows, fee)
    release = Release(scope["months"])
    comparisons = {control: {} for control in CONTROLS}
    for control, item in comparisons.items():
        item["total_log_bp"] = release.mean([v["total"] for v in effects[control]],
                                            10_000, identical=identical[control])
        item["point_at_least_delta"] = (
            means[control]["total"] >= DELTA if item["total_log_bp"] is not None else None
        )
    for control, item in comparisons.items():
        component_series = tuple([v[k] for v in effects[control]] for k in EFFECT_COLUMNS)
        publish = release.allow(component_series, identical=identical[control])
        for key, name in EFFECT_COLUMNS.items():
            item[name] = round(10_000 * means[control][key], 6) if publish else None
        item["zero_equity_months"] = zero_cases[control]
        for metric, gap in GAP_COLUMNS.items():
            difference = [a - b for a, b in zip(levels["mix"][metric], levels[control][metric], strict=True)]
            if metric == "downside_bp" and abs(fsum(difference) / scope["months"] - means[control]["downside"]) > TOL:
                raise ValueError("Сверка отрицательной части")
            item[gap] = release.mean(difference, LEVEL_COLUMNS[metric], identical=identical[control])

    absolute = {}
    for policy, metrics in levels.items():
        absolute[policy] = {key: release.mean(metrics[key], scale) for key, scale in LEVEL_COLUMNS.items()}
        absolute[policy]["loss_months"] = sum(metrics["loss"])
        absolute[policy]["loss_frequency_pct"] = round(100 * sum(metrics["loss"]) / scope["months"], 6)
    return dict(status="OK", actual_execution="UNKNOWN", independent_result="UNKNOWN",
                scope=scope, delta_log_bp=round(10_000 * DELTA, 6), comparisons=comparisons,
                levels=absolute)


def number(value, digits=3, signed=False):
    if value is None:
        return "UNKNOWN"
    value = round(value, digits) or 0
    return (f"{value:+.{digits}f}" if signed else f"{value:.{digits}f}").replace(".", ",")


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
        "два порядка замены доли и состава. Состав включает список бумаг и их веса внутри акционной части. "
        "При пустой корзине ее r принимается равным r другой стороны, поэтому весь эффект акций "
        "относится к доле. При двух пустых корзинах оба акционных вклада равны нулю",
        "",
        "| Контроль | Чистый разрыв | Издержки | Доля | Состав | Пустая смесь | Пустой контроль | Обе пусты |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for control, item in pairs.items():
        amounts = " | ".join(number(item[key], signed=True) for key in
                             ("total_log_bp", *EFFECT_COLUMNS.values()))
        zero = item["zero_equity_months"]
        text.append(f"| {control} | {amounts} | {zero['mix_only']} | {zero['control_only']} | {zero['both']} |")
    text.extend([
        "",
        "Вклады даны в средних логарифмических б.п. за месяц, в направлении смесь минус контроль. "
        "Три последние колонки дают число месяцев, когда пуста только смесь, только контроль или обе стороны. "
        "Сумма трех вкладов сверена с чистым разрывом по каждому месяцу и в среднем",
        "",
        "| Действие | Оборот, % входа | Доля акций, % после затрат | Средняя потеря, б.п. входа | Месяцы с потерей | Частота потерь, % |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ])
    for policy, item in result["levels"].items():
        amounts = " | ".join(number(item[key]) for key in LEVEL_COLUMNS)
        text.append(f"| {policy} | {amounts} | {item['loss_months']} | {number(item['loss_frequency_pct'], 2)} |")
    text.extend([
        "",
        "В оборот входят обе стороны сделок. Средняя потеря равна среднему max(0, 1 − G) "
        "за все месяцы, частота - доле месяцев с G < 1",
        "",
        "| Контроль | Разность оборота, п.п. | Разность доли, п.п. | Разность потери, б.п. входа |",
        "| --- | ---: | ---: | ---: |",
    ])
    for control, item in pairs.items():
        gaps = " | ".join(number(item[key], signed=True) for key in GAP_COLUMNS.values())
        text.append(f"| {control} | {gaps} |")

    main = pairs["by_H"]
    text.append("")
    if main["total_log_bp"] is not None:
        text.append(f"Относительно выбора по прогнозу H смесь дала "
                    f"{number(main['total_log_bp'], signed=True)} логарифмического б.п. в месяц")
    elif scope["switches"] < MIN_MONTHS:
        text.append(f"В основной паре число смен решения равно {scope['switches']} при минимуме "
                    f"{MIN_MONTHS} ненулевых месяцев для публикации денежного эффекта. "
                    "Разрыв и его вклады в открытой таблице имеют статус UNKNOWN")
        if scope["H_B"] == 0:
            text[-1] += ". Прогноз H всегда выбрал H, поэтому постоянное действие H дает ту же пару"
    else:
        text.append("Публикуемая величина разрыва против выбора по прогнозу H - UNKNOWN")

    descriptions = {
        "B": "При сравнении с постоянным B",
        "M": "При сравнении с собственным решением Марковица",
    }
    names = dict(cost_log_bp="издержки", exposure_log_bp="доля акций",
                 composition_log_bp="состав")
    for control, description in descriptions.items():
        item = pairs[control]
        if all(item[key] is not None for key in ("total_log_bp", *names)):
            largest = max(names, key=lambda key: abs(item[key]))
            text.extend([
                "",
                f"{description} чистый разрыв составил "
                f"{number(item['total_log_bp'], signed=True)} логарифмического б.п. в месяц. "
                f"Наибольший по модулю вклад дал фактор «{names[largest]}» "
                f"({number(item[largest], signed=True)}). Разность средней потери составила "
                f"{number(item['downside_gap_bp'], signed=True)} простого б.п. от входящего капитала",
            ])
            if control == "B" and item["composition_log_bp"] > item["cost_log_bp"] > 0 > item["exposure_log_bp"]:
                text[-1] += ". Изменение доли уменьшило преимущество, а экономия комиссии дала меньший вклад, чем состав"
            if control == "M" and item["exposure_log_bp"] > 0 > max(item["cost_log_bp"], item["composition_log_bp"]):
                text[-1] += ". Состав и комиссия частично погасили положительный вклад доли акций"

    delta = number(result["delta_log_bp"])
    if any(pairs[key]["point_at_least_delta"] is False for key in CONTROLS[:3]):
        text.extend(["", f"Точечный критерий пользы переключения не выполнен. Для трех обязательных "
                     f"сравнений требуется не менее {delta} логарифмического б.п. в месяц в каждом "
                     "и положительная нижняя граница парного интервала"])
    if pairs["M"]["point_at_least_delta"] is False:
        text.extend(["", f"Разрыв относительно Марковица ниже порога {delta} логарифмического б.п. "
                     "в месяц. Положительной точечной оценки для прохождения критерия недостаточно"])

    text.extend([
        "",
        "UNKNOWN в таблицах обозначает недостаточную опору для публикации или подавление "
        "связанных средних, из разности которых можно было бы восстановить малый итог",
    ])
    text.extend([
        "",
        "Пример учета. При входе 10 000 USD и обороте 100% комиссия 3 б.п. оставляет A = 0,9997. "
        "При q = 60% и r = 1% получается G = 1,0056982, или 10 056,982 USD. "
        "Повторное вычитание 3 USD после этого расчета даст 10 053,982 USD и занизит результат "
        "еще на 3 простых б.п. от входящего капитала",
        "",
        "Это условное сравнение фиксированных месячных решений на данных разработки. "
        "Доли непрерывны, используется тариф 3 б.п. на сторону и условная доступность выручки "
        "в пределах месяца. Для сквозного счета переключения, независимой проверки и фактического "
        "исполнения вывод остается UNKNOWN",
    ])
    return "\n".join(text) + "\n"


def write(out, result):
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
        result = dict(status="UNKNOWN", reason="Недоступен закрепленный вход", scope=dict.fromkeys(SCOPE_KEYS))
    except (ArithmeticError, KeyError, TypeError, ValueError, StopIteration, RuntimeError):
        result = dict(status="STOP", reason="Нарушена структура или сверка закрепленного входа",
                      scope=dict.fromkeys(SCOPE_KEYS))
    write(out, result)
    print(result["status"])
    return int(result["status"] != "OK")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py ROOT OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
