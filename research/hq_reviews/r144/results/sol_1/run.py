"""Локальный экономический результат на общем календаре"""

import csv
from decimal import Decimal
import json
from math import fsum
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from r144 import feed
from api import CONTROLS, action, block_indices, bounds, contrast, prepare, switches
from publication import EPS, MIN_SUPPORT, disclose, support


BLOCKS = (6, 3, 12)
REV = "db388d050897a0617dcd03a6e4f5bddb59ab8bd9"
CONTROLS_TEXT = {"by_H": "выбор по H", "H": "постоянное H", "B": "постоянное B",
                 "M": "исходное M", "by_B": "выбор по B", "by_fee": "выбор по комиссии"}


class StudyStop(ValueError):
    """Причина остановки без сведений об отдельных срезах"""


def verify(ok, reason):
    if not ok:
        raise StudyStop(reason)


def criterion(mean, low, high, changed):
    if not changed:
        return "IDENTITY"
    if mean >= feed.DELTA and low > 0:
        return "ADVANTAGE"
    if mean <= -feed.DELTA and high < 0:
        return "CONTROL_ADVANTAGE"
    if -feed.DELTA < low and high < feed.DELTA:
        return "EQUIVALENT"
    return "UNKNOWN"


def perfect_information(samples):
    mean_spread = fsum(g["B"] - g["H"] for _, g in samples) / len(samples)
    best = "B" if mean_spread > 0 else "H"
    upper = {key: tuple(max(g["H"], g["B"]) - g[action(choices, key)] for choices, g in samples)
             for key in CONTROLS}
    regret = tuple(max(g["H"], g["B"]) - g[choices["mix"]] for choices, g in samples)
    return best, upper, regret


def summarize_switches(samples, ready, series, routes, visible):
    rows = []
    for label, mask in (("calendar", (True,) * len(samples)), ("active", ready)):
        n = sum(mask)
        for direction in ("B", "H", "all"):
            taken = [i for i, ((choice, _), allowed) in enumerate(zip(samples, mask, strict=True))
                     if allowed and choice["mix"] != choice["H"]
                     and (choice["mix"] == direction or direction == "all")]
            correctly = sum(series[i] > 0 for i in taken)
            ties = sum(series[i] == 0 for i in taken)
            key = ("mean", "by_H") if direction == "all" else ("switch", direction)
            contributions = series if direction == "all" else routes[direction]
            amount = fsum(x for x, allowed in zip(contributions, mask, strict=True) if allowed) / n
            rows.append(dict(
                window=label, direction=direction, months=n, changes=len(taken),
                correct=correctly, ties=ties, incorrect=len(taken) - correctly - ties,
                correct_pct=f"{100 * correctly / len(taken):.3f}" if len(taken) >= MIN_SUPPORT else "WITHHELD",
                nonzero_months=support(tuple(contributions[i] for i in taken)),
                contribution_sign="positive" if amount > 0 else "negative" if amount < 0 else "zero",
                contribution_bp=f"{10000 * amount:.6f}" if key in visible else "WITHHELD",
            ))
    return rows


def study(rows):
    samples = prepare(rows)
    ready = tuple(r["ready"] for r in rows)
    n = len(rows)
    verify(n == 270 and sum(ready) == 205, "Нарушена общая календарная поддержка")
    counts = {c: sum(choices["mix"] != action(choices, c) for choices, _ in samples) for c in CONTROLS}
    scope = dict(months=n, ready=sum(ready),
                 mix_B=sum(choices["mix"] == "B" for choices, _ in samples),
                 H_B=sum(choices["H"] == "B" for choices, _ in samples), switches=counts["by_H"])
    verify(all(flag or (all(c == "H" for c in choices.values()) and g["B"] == g["H"] == g["M"])
               for flag, (choices, g) in zip(ready, samples, strict=True)),
           "Денежный месяц расходится с общим счетом")
    values = {c: contrast(samples, c) for c in CONTROLS}
    means = {c: fsum(d) / n for c, d in values.items()}
    routes = dict(zip(("B", "H"), switches(samples), strict=True))
    best, oracle, regret = perfect_information(samples)
    upper = {c: fsum(d) / n for c, d in oracle.items()}
    missed = fsum(regret) / n
    verify(all(fsum((b, h)) == d for b, h, d in zip(*routes.values(), values["by_H"], strict=True)),
           "Разложение переключений расходится с парной разностью")
    verify(all(abs(upper[c] - means[c] - missed) <= EPS for c in CONTROLS),
           "Верхняя граница не сходится с выбором смеси")

    groups = {("mean", c): (d,) for c, d in values.items()}
    groups.update({("switch", c): (d,) for c, d in routes.items()})
    groups["regret"] = (regret,)
    for c in (best, *(c for c in CONTROLS if c != best)):
        groups["oracle", c] = (oracle[c],)

    intervals, states = {}, {}
    for length in BLOCKS:
        indices = block_indices(n, length)
        for c, d in values.items():
            endpoints, witnesses = bounds(d, indices)
            verify(all(abs(fsum(v) / n - end) <= 1e-14
                       for v, end in zip(witnesses, endpoints, strict=True)),
                   "Граница не согласована с календарными блоками")
            intervals[c, length] = endpoints
            groups["interval", c, length] = witnesses
            states[c, length] = criterion(means[c], *endpoints, counts[c])

    visible = disclose(groups, ready)
    comparisons = []
    for c, d in values.items():
        mean = f"{10000 * means[c]:.6f}" if ("mean", c) in visible else "WITHHELD"
        for length in BLOCKS:
            low, high = intervals[c, length]
            lo_n, hi_n = (
                sum(abs(x) > EPS and abs(v) > EPS for x, v in zip(d, witness, strict=True))
                for witness in groups["interval", c, length]
            )
            release = ("interval", c, length) in visible and min(lo_n, hi_n) >= MIN_SUPPORT
            comparisons.append(dict(
                control=c, block=length, n=n, different_actions=counts[c], mean_bp=mean,
                mean_sign="positive" if means[c] > 0 else "negative" if means[c] < 0 else "zero",
                low_bp=f"{10000 * low:.6f}" if release else "WITHHELD",
                high_bp=f"{10000 * high:.6f}" if release else "WITHHELD",
                nonzero_months=support(d), low_support=lo_n, high_support=hi_n,
                criterion=states[c, length],
            ))
    joint = {str(length): dict(
        three_controls=all(states[c, length] == "ADVANTAGE" for c in ("by_H", "H", "B")),
        against_m=states["M", length] == "ADVANTAGE",
    ) for length in BLOCKS}
    switch_rows = summarize_switches(samples, ready, values["by_H"], routes, visible)
    oracle_rows = [dict(
        control=c, n=n, nonzero_months=support(oracle[c]),
        upper_bp=f"{10000 * upper[c]:.6f}" if ("oracle", c) in visible else "WITHHELD",
        threshold_reachable=upper[c] >= feed.DELTA, best_constant=(c == best),
    ) for c in CONTROLS]
    best_row = next(r for r in oracle_rows if r["best_constant"])
    regret_bp = f"{10000 * missed:.6f}" if "regret" in visible else "WITHHELD"
    oracle_summary = dict(best_constant=best, upper_bp=best_row["upper_bp"], regret_bp=regret_bp,
                          threshold_reachable=best_row["threshold_reachable"],
                          regret_nonzero_months=support(regret))
    return scope, comparisons, switch_rows, oracle_rows, joint, oracle_summary


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def section(scope, comparisons, switch_rows, oracle_rows, joint, oracle):
    def ru(value):
        return "ограничено" if value == "WITHHELD" else value.replace(".", ",")

    def interval(r):
        if r["low_bp"] == "WITHHELD":
            return "ограничено"
        return f"от {ru(r['low_bp'])} до {ru(r['high_bp'])}"

    description = dict(ADVANTAGE="преимущество смеси", CONTROL_ADVANTAGE="преимущество контроля",
                       EQUIVALENT="практически равны", IDENTITY="одно действие", UNKNOWN="неопределенно")
    indexes = {(r["control"], r["block"]): r for r in comparisons}
    confidence = []
    for c in CONTROLS:
        row = indexes[c, 6]
        fields = (CONTROLS_TEXT[c], ru(row["mean_bp"]), *(interval(indexes[c, b]) for b in (3, 6, 12)),
                  row["nonzero_months"], description[row["criterion"]])
        confidence.append("| " + " | ".join(map(str, fields)) + " |")
    switching = []
    signs = dict(positive="+", negative="−", zero="0")
    for r in switch_rows:
        fields = ("Все" if r["window"] == "calendar" else "С допуском", r["months"],
                  "оба" if r["direction"] == "all" else f"к {r['direction']}",
                  r["changes"], r["correct"], r["ties"], r["incorrect"], ru(r["correct_pct"]),
                  signs[r["contribution_sign"]], ru(r["contribution_bp"]))
        switching.append("| " + " | ".join(map(str, fields)) + " |")
    ceilings = [
        f"| {CONTROLS_TEXT[r['control']]} | {ru(r['upper_bp'])} | "
        f"{'да' if r['threshold_reachable'] else 'нет'} |"
        for r in oracle_rows
    ]
    main = indexes["by_H", 6]
    if main["criterion"] == "IDENTITY":
        head = "Смесь и прогноз H приводят к одному действию на всем календаре"
    elif main["mean_bp"] == "WITHHELD":
        head = (
            f"Смесь изменила выбор по H в {scope['switches']} из {scope['months']} месяцев. "
            f"Итог по S01 - {description[main['criterion']]}. "
            f"Численные среднее и границы ограничены из-за малой поддержки"
        )
    else:
        head = (
            f"Выбор по смеси относительно выбора по H дает в среднем {ru(main['mean_bp'])} "
            f"логарифмического б.п. за месяц. Итог по S01 - {description[main['criterion']]}"
        )
    central = ("Преимущество смеси подтверждено сразу по трем основным контролям"
               if joint["6"]["three_controls"] else
               "Критерий одновременного преимущества по трем основным контролям не выполнен")
    markowitz = ("Критерий преимущества над исходным решением M выполнен"
                 if joint["6"]["against_m"] else "Месячный эффект относительно M не прошел критерий преимущества")
    threshold = ru(f"{10000 * feed.DELTA:.3f}")
    best, ceiling, regret = (oracle[k] for k in ("best_constant", "upper_bp", "regret_bp"))
    frontier = f"Лучшая постоянная структура по этому календарю - {best}"
    if ceiling != "WITHHELD":
        frontier += f". При знании исхода верхняя прибавка к ней равна {ru(ceiling)} б.п. за месяц"
    else:
        frontier += ". Верхняя прибавка при знании исхода достигает порога" if oracle["threshold_reachable"] else (
            ". Верхняя прибавка при знании исхода ниже порога"
        )
    if regret != "WITHHELD":
        frontier += f". Разрыв между таким выбором и смесью равен {ru(regret)} б.п. за месяц"
    if "WITHHELD" not in (ceiling, regret):
        if Decimal(ceiling) > 0:
            share = 100 * Decimal(regret) / Decimal(ceiling)
            frontier += f". Это {ru(f'{share:.2f}')}% верхней прибавки"
    elif ceiling == "WITHHELD" and regret != "WITHHELD":
        frontier += (
            ". Разность между верхней прибавкой и разрывом раскрыла бы эффект смеси к лучшей "
            "постоянной структуре. Поэтому верхняя прибавка и доля упущенного выигрыша ограничены"
        )
    same_h = ""
    if scope["H_B"] == 0:
        same_h = "На этих данных by_H всегда выбирает H. Оба контроля дают одинаковый результат"
    sensitivity = ""
    if all(indexes[c, b]["criterion"] == indexes[c, 6]["criterion"] for c in CONTROLS for b in (3, 12)):
        sensitivity = "На блоках три и двенадцать месяцев итоговые категории всех сравнений сохраняются"
    m = indexes["M", 6]
    m_story = ""
    if m["mean_bp"] != "WITHHELD":
        m_story = (f"Оценка относительно M составляет {ru(m['mean_bp'])} б.п. за месяц, "
                   f"95% интервал {interval(m)} б.п").rstrip(".")
    return f"""# Экономический эффект выбора структуры Келли

{head}

{central}. {markowitz}

{m_story}

На каждом из {scope['months']} месячных переходов до июня 2019 года три готовые структуры оцениваются из одного входящего состояния M. Общий календарь включает {scope['months'] - scope['ready']} денежных месяцев. Комиссия на сторону составляет 3 б.п. Имена by_H и by_B обозначают выбор между H и B по соответствующему прогнозу. Постоянные H и B выбирают свою структуру на всех датах. M сохраняет собственное исходное решение

## Парные эффекты и интервалы

Сумма парных разностей ln G после комиссии делится на число месяцев полного календаря. Для каждого блочного интервала использовано 10 000 круговых выборок, стартовые индексы одни для всех пар на данной длине. Основной блок - шесть месяцев, три и двенадцать заданы для чувствительности. Для преимущества нужна средняя прибавка не ниже {threshold} логарифмического б.п. в месяц при строго положительной нижней границе. Для практического равенства весь интервал лежит строго внутри полосы ±{threshold} б.п

| Смесь против | Среднее, б.п. | Блок 3, б.п. | Блок 6, б.п. | Блок 12, б.п. | Ненулевых месяцев | Итог, блок 6 |
|---|---:|---|---|---|---:|---|
{chr(10).join(confidence)}

Сравнение с by_H меняет источник прогноза при неизменном выборе из двух готовых предложений. Сравнения с постоянными H и B показывают эффект смены действия, а сравнение с M - эффект относительно другой структуры портфеля. {same_h}

{sensitivity}

## Переключения относительно by_H

Смесь выбрала B в {scope['mix_B']} месяцах, прогноз H - в {scope['H_B']}. Правильным считается изменение действия, после которого наблюдаемый лог-рост оказался выше. Равный исход входит в знаменатель доли правильных отдельно. Переключение к B вносит разрыв B − H, переключение к H - разрыв H − B. Для общего вклада знаменатель равен {scope['months']}, для активной группы - {scope['ready']}

| Окно | Месяцев | Переход | Изменений | Правильных | Равных | Ошибок | Правильных, % | Знак | Вклад, б.п. |
|---|---:|---|---:|---:|---:|---:|---:|---|---:|
{chr(10).join(switching)}

В условном примере с двумя месяцами смесь меняет H на B при разрыве B − H +10 б.п. и B на H при разрыве +20 б.п. Вклады в общий среднемесячный результат равны +5 и −10 б.п. Знак вклада зависит от исхода, а название перехода - от решения

## Граница при знании исхода

{frontier}

Граница использует лучший из двух логарифмов H и B на каждой дате. Из него вычитается результат соответствующего контроля. Даже для M в максимуме участвуют только H и B. Знание исхода здесь служит расчету верхней оценки

| Контроль | Верхняя прибавка, б.п. | Достижим ли порог в верхней оценке |
|---|---:|---|
{chr(10).join(ceilings)}

Все сравнения относятся к последовательности разовых проб на сохраненном счете M. Граница при знании исхода, точность прогноза, фактическое исполнение и результат самостоятельного счета отвечают на разные вопросы

[Интервалы](contrasts.csv), [переключения](switches.csv), [границы](oracle.csv), [порог S01](https://github.com/BolgovAlex/vkr-portfolio-research/blob/{REV}/research/stage_close/s01/README.md?plain=1#L13)
"""


def run(data, output):
    output.mkdir()
    scope, reason = {}, None
    status = "OK"
    try:
        rows = tuple(feed.walk(data))
        scope, comparisons, switch_rows, oracle_rows, joint, oracle = study(rows)
    except StudyStop as error:
        status, reason = "STOP", str(error)
    except (FileNotFoundError, KeyError):
        status, reason = "UNKNOWN", "Отсутствует обязательный файл или поле разрешенного потока"
    except (ValueError, StopIteration, ArithmeticError, RuntimeError, OSError):
        status, reason = "STOP", "Ошибка календаря, множителей или численной оценки"
    summary = dict(scope=scope, status=status)
    if status == "OK":
        write_csv(output / "contrasts.csv", comparisons)
        write_csv(output / "switches.csv", switch_rows)
        write_csv(output / "oracle.csv", oracle_rows)
        summary.update(joint=joint, perfect_information=oracle, threshold_log_bp=10000 * feed.DELTA)
        chapter = section(scope, comparisons, switch_rows, oracle_rows, joint, oracle)
    else:
        summary["reason"] = reason
        chapter = f"# Экономический эффект выбора структуры Келли\n\n{status} - {reason}\n"
    (output / "section.md").write_text(chapter, encoding="utf-8")
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    return status


if __name__ == "__main__":
    repo, destination, data = map(Path, sys.argv[1:])
    if not (repo / "research/hq_reviews/r144/CONTRACT.md").is_file():
        raise SystemExit("Нужен корень копии R144")
    print(run(data, destination))
