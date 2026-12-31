"""Один проход по готовым пакетам, выходы только на общей базе"""

from collections import Counter
import csv
from decimal import Decimal
from itertools import combinations
import json
from math import fsum
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import feed, structure
from bounds import CAUSES, loss_by_limit
from publication import disclose


GOALS = ("robust", *(goal for goal in feed.RULES if goal != "robust"))
METRICS = ("stock", "kept", "bought", "forced", "voluntary", "turnover", "fee", "shift", "free")
EXPENSES = ("fee", "shift")
PAIRS = (("simple", "radial"), ("retain", "radial"), ("retain", "simple"))
RESERVE = ("unused", "buy_buffer", "sell_buffer", *CAUSES)


class StudyStop(ValueError):
    """Причина остановки без сведений о строке входа"""


def verify(condition, reason):
    if not condition:
        raise StudyStop(reason)


def near(first, second):
    return abs(first - second) <= feed.TOL


def on_signal(s):
    """Вычисления до выдачи исхода, без изменения сохраненного состояния"""
    values, binding = {}, {}
    c, e = s["c"], s["e"]
    q = fsum((*c, e))
    for goal in GOALS:
        packages = s["plans"][goal]
        for method in feed.METHODS:
            p = packages[method]
            row = structure(s, goal, method)
            row["stock"] = p["F"]
            values.update({(goal, method, key): value for key, value in row.items()})
            verify(
                near(row["kept"] + row["bought"], p["F"])
                and near(row["bought"], p["B"])
                and near(row["forced"] + row["voluntary"], p["S"])
                and near(row["turnover"], q + p["F"] - 2 * row["kept"])
                and near(1 - row["fee"] - row["shift"], p["A"]),
                "Нарушена сверка оборота или издержек",
            )
            verify(
                row["free"] >= -feed.TOL
                and near(row["free"] + (1 - feed.SELL) * p["S"], p["cash"]),
                "Нарушена граница доступных денег",
            )
            values[goal, "slack", method] = 0.8 * p["A"] - p["F"]

        simple, retain = packages["simple"], packages["retain"]
        start, end = simple["A0"], retain["A"]
        verify(end >= start - feed.TOL, "Резерв выше капитала точного пакета")
        pieces, binding[goal], lower, upper = loss_by_limit(
            start, max(start, end), c, s["targets"][goal], (1 - q) / (1 + feed.BUY),
        )
        verify(near(lower, simple["F"]) and near(upper, retain["F"]),
               "Границы вложения расходятся с готовыми пакетами")
        verify(near(fsum(pieces.values()), retain["F"] - simple["F"]),
               "Вклад границ расходится с потерей вложения")
        unused = simple["A"] - start
        buy_buffer = feed.BUY * (simple["Bmax"] - simple["B"])
        sell_buffer = feed.SELL * values[goal, "simple", "kept"]
        verify(unused >= -feed.TOL and near(unused, buy_buffer + sell_buffer),
               "Излишек резерва не сходится")
        reserve = dict(unused=unused, buy_buffer=buy_buffer, sell_buffer=sell_buffer, **pieces)
        values.update({(goal, "reserve", key): float(value) for key, value in reserve.items()})
        for i, j in PAIRS:
            values[goal, i, j, "stock"] = packages[i]["F"] - packages[j]["F"]
    return values, binding


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def number(mean, scale):
    return "WITHHELD" if mean is None else f"{mean * scale:.6f}"


def tables(strict, ready, bindings):
    def series(key):
        return tuple(v[key] for v in strict)

    columns = {}
    for goal in GOALS:
        for method in feed.METHODS:
            columns[goal, method, "stock"] = series((goal, method, "stock"))
        for i, j in PAIRS:
            columns[goal, i, j, "stock"] = series((goal, i, j, "stock"))
        for metric in RESERVE:
            columns[goal, "reserve", metric] = series((goal, "reserve", metric))
        for method in feed.METHODS:
            for metric in METRICS[1:]:
                columns[goal, method, metric] = series((goal, method, metric))

    # Эти уровни robust уже есть в R137 на той же поддержке
    known = tuple(columns["robust", method, "stock"] for method in ("retain", "radial"))
    related = [series((goal, "slack", method)) for goal in GOALS for method in feed.METHODS]
    for goal in GOALS:
        for group in (*combinations(CAUSES, 2), *combinations(CAUSES, 3)):
            related.append(tuple(fsum(strict_row[goal, "reserve", cause] for cause in group)
                                 for strict_row in strict))
    published = disclose(columns, ready, feed.TOL, known=known, related=related)

    structure_rows, comparison_rows, reserve_rows, captured = [], [], [], {}
    for goal in GOALS:
        for method in feed.METHODS:
            row = dict(target=goal, method=method, n=len(strict))
            for metric in METRICS:
                bp = metric in EXPENSES
                row[f"{metric}_{'bp' if bp else 'pp'}"] = number(
                    published[goal, method, metric], 10000 if bp else 100,
                )
            structure_rows.append(row)
        for i, j in PAIRS:
            key = goal, i, j, "stock"
            diff = columns[key]
            row = dict(target=goal, comparison=f"{i}-{j}", n=len(strict),
                       difference_bp=number(published[key], 10000),
                       higher=sum(v > feed.TOL for v in diff),
                       same=sum(abs(v) <= feed.TOL for v in diff),
                       lower=sum(v < -feed.TOL for v in diff))
            comparison_rows.append(row)
        numerator = published[goal, "simple", "radial", "stock"]
        denominator = published[goal, "retain", "radial", "stock"]
        if goal == "robust":
            simple_mean, retain_mean, radial_mean = (
                fsum(columns[goal, method, "stock"]) / len(strict)
                for method in ("simple", "retain", "radial")
            )
            verify(
                (numerator is None or near(numerator, simple_mean - radial_mean))
                and (denominator is None or near(denominator, retain_mean - radial_mean)),
                "Разность средних не совпадает с парным расчетом",
            )
        captured[goal] = (
            round(100 * numerator / denominator, 6)
            if numerator is not None and denominator is not None and denominator > 0 else None
        )
        for metric in RESERVE:
            key = goal, "reserve", metric
            active = (sum(metric in b[goal] for b in bindings) if metric in CAUSES[:3]
                      else sum(len(b[goal]) > 1 for b in bindings) if metric == "joint"
                      else "")
            reserve_rows.append(dict(
                target=goal, component=metric, n=len(strict), active_at_start=active,
                nonzero=sum(abs(v) > feed.TOL for v in columns[key]),
                mean_bp=number(published[key], 10000),
            ))
    return structure_rows, comparison_rows, reserve_rows, captured


def section(scope, structures, comparisons, reserves, captured):
    def ru(value):
        if value == "WITHHELD":
            return "ограничено"
        return str(value).replace(".", ",")

    def rounded(value, places):
        return ru(f"{Decimal(value):.{places}f}")

    structure_lines, comparison_lines, reserve_lines = [], [], []
    robust = {r["method"]: r for r in structures if r["target"] == "robust"}
    robust_reserve = {r["component"]: r for r in reserves if r["target"] == "robust"}
    for row in structures:
        if row["target"] == "robust":
            columns = (row["method"], *(row[f"{m}_{'bp' if m in EXPENSES else 'pp'}"]
                                        for m in METRICS))
            structure_lines.append("| " + " | ".join(map(ru, columns)) + " |")
    for goal in GOALS:
        rows = [r for r in comparisons if r["target"] == goal]
        columns = (goal, *(r["difference_bp"] for r in rows),
                   "ограничено" if captured[goal] is None else captured[goal])
        comparison_lines.append("| " + " | ".join(map(ru, columns)) + " |")
    labels = dict(
        unused="Резерв сверх фактических затрат simple", buy_buffer="Запас по покупкам",
        sell_buffer="Запас по продажам", stock_cap="Общий потолок акций",
        individual_caps="Потолки по выпускам", cash="Доступные деньги",
        joint="Совпавшие границы",
    )
    for r in reserves:
        if r["target"] == "robust":
            cells = labels[r["component"]], r["active_at_start"], r["nonzero"], ru(r["mean_bp"])
            reserve_lines.append("| " + " | ".join(str(x) if x != "" else "-" for x in cells) + " |")
    gains = [r for r in comparisons if r["target"] == "robust"]
    capture = captured["robust"]
    finding = (
        f"При цели robust простое правило сохраняет {ru(capture)}% выигрыша по вложению "
        f"относительно равномерного сокращения. Оно добавляет {ru(gains[0]['difference_bp'])} б.п. "
        f"входящего капитала, точный расчет добавляет {ru(gains[1]['difference_bp'])} б.п."
        if capture is not None else
        "Численная доля эффекта вложения для robust ограничена правилами публикации или знаменателем"
    )
    cap_months = (
        f"Точный расчет добавляет к simple больше численного допуска в {gains[2]['higher']} "
        f"из {scope['strict_signals']} месяцев"
    )
    if gains[2]["difference_bp"] != "WITHHELD":
        cap_months += f", средняя прибавка составляет {ru(gains[2]['difference_bp'])} б.п. капитала"
    trade_story = ""
    costs = ("turnover_pp", "voluntary_pp", "fee_bp", "shift_bp")
    simple, radial = robust["simple"], robust["radial"]
    if all(row[k] != "WITHHELD" for row in (simple, radial) for k in costs):
        turnover_drop = Decimal(radial["turnover_pp"]) - Decimal(simple["turnover_pp"])
        expense_drop = sum(Decimal(radial[k]) - Decimal(simple[k]) for k in costs[-2:])
        trade_story = (
            f"При переходе от radial к simple на цели robust средний оборот уменьшается "
            f"на {rounded(turnover_drop, 2)} п.п. капитала, расходы - на {rounded(expense_drop, 2)} б.п. "
            f"Прочие продажи снижаются с {rounded(radial['voluntary_pp'], 2)} до "
            f"{rounded(simple['voluntary_pp'], 2)} п.п. Обязательные выходы одинаковы"
        )
    reserve_story = ""
    unused = robust_reserve["unused"]["mean_bp"]
    sell = robust_reserve["sell_buffer"]["mean_bp"]
    stock = robust_reserve["stock_cap"]["mean_bp"]
    joint = robust_reserve["joint"]["mean_bp"]
    gap = gains[2]["difference_bp"]
    if "WITHHELD" not in (unused, sell, stock, joint, gap):
        combined = Decimal(gap) - Decimal(stock) - Decimal(joint)
        reserve_story = (
            f"Из {rounded(unused, 3)} б.п. неиспользованного резерва {rounded(sell, 3)} б.п. "
            f"приходятся на резерв под продажу позиций, оставшихся в пакете. Общий потолок "
            f"объясняет {rounded(stock, 3)} б.п. потери вложения. Еще {rounded(combined, 3)} б.п. "
            f"совместно приходятся на кассу и индивидуальные потолки"
        )
    return f"""# Ограничение покупок при задержке выручки

{finding.rstrip(".")}

Каждая проба начинается с сохраненного состояния исторического Келли. В среднем учтены все {scope['strict_signals']} месячных переходов с окончанием по 28 июня 2019 года, включая {scope['strict_signals'] - scope['strict_ready']} переходов без допущенного состава. Знаменатель каждого показателя - капитал при входе в пробу. Выручка всех продаж остается недоступной до оплаты покупок. Комиссия и неблагоприятный сдвиг цены составляют по 10 б.п. на сторону, база комиссии включает ценовой сдвиг

| Цель robust | Акции, п.п. | Удержано, п.п. | Покупки, п.п. | Выходы, п.п. | Прочие продажи, п.п. | Оборот, п.п. | Комиссия, б.п. | Сдвиг, б.п. | Доступно, п.п. |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
{chr(10).join(structure_lines)}

{trade_story}

При входящей стоимости акций Q, стоимости после сделок F и удержанном объеме K покупки равны F − K, продажи Q − K. Оборот обеих сторон равен Q + F − 2K. Обязательные выходы входят в Q и в продажи. Доступный остаток после покупок равен 1 − Q − (1 + a)B, где a - дополнительные расходы покупки, B - ее номинал по исходным отметкам. Требование по продаже учитывается в стоимости счета отдельно

На условном счете 100 000 USD прежняя связанная позиция стоит 8 000 USD, обязательный выход 90 000 USD, свободно 2 000 USD. При целях по 8 000 USD на старый и новый выпуск simple оставляет старую позицию и покупает новую на 1 996,01 USD по исходной отметке. Номинал и расходы покупки вместе равны 2 000 USD. Оборот равен 98 000 + 9 996,01 − 2 × 8 000 = 91 996,01 USD

## Как резерв ограничивает вложение

При расчетном капитале A предельная стоимость акций равна минимуму 0,8A, суммы индивидуальных пределов min(wᵢ, 0,1A) и суммы удерживаемых акций с покупками за прежние деньги. Simple берет этот минимум при A₀ = 1 − a × Bmax − b × Q, где b - ставка дополнительных расходов на продажу, а Bmax - сумма превышений цели над прежней позицией по выпускам. Неиспользованный запас simple равен a × (Bmax − B) + b × K. Он остается на счете

Потеря вложения относительно retain равна приросту нижней огибающей от A₀ до капитала retain после затрат. Прямые между точками излома пересекаются конечное число раз. На каждом участке учитывается прирост только одной нижней границы, а совпадения попадают в отдельную строку. Если кассовая граница горизонтальна, увеличение A вложения не добавляет. В остальных случаях кассовая граница может расти за счет более высокого потолка уже удерживаемых позиций

| Цель robust | Дат активной границы при A₀ | Дат ненулевого вклада | Среднее, б.п. капитала |
|---|---:|---:|---:|
{chr(10).join(reserve_lines)}

Первые три строки относятся к запасу затрат. Остальные строки относятся к потерянному вложению. На одной дате могут быть активны несколько границ и меняться ограничение внутри отрезка. Счетчики дат поэтому могут пересекаться. Вклад каждого участка в денежное разложение учтен один раз. {cap_months}

{reserve_story}

## Сравнение пяти целей

| Цель | Simple − radial, б.п. | Retain − radial, б.п. | Retain − simple, б.п. | Сохранено выигрыша, % |
|---|---:|---:|---:|---:|
{chr(10).join(comparison_lines)}

Доля выигрыша - отношение двух средних прибавок вложения на одной базе при положительном знаменателе. Вывод касается вложения и затрат непрерывных пакетов в разовых пробах. Доходность требует отдельного расчета исходов, фактическое исполнение и доступность выручки - подтвержденных проводок. Измененные доли не переносятся между датами. За следующие 30 месяцев доступны только счетчики знаков

[Структура оборота и затрат](structure.csv), [сравнение вложения](comparison.csv), [границы резерва](reserve.csv)
"""


def run(data, output):
    output.mkdir()
    scope = dict(signals=0, ready=0, strict_signals=0, strict_ready=0)
    strict, ready, bindings = [], [], []
    late = Counter()
    status, reason = "OK", None
    day = ""
    try:
        for s, (values, active), _ in feed.walk(data, on_signal):
            verify(s["day"] > day, "Календарь содержит повтор или нарушен порядок")
            day = s["day"]
            scope["signals"] += 1
            scope["ready"] += s["ready"]
            if s["end"] <= feed.STRICT_END:
                scope["strict_signals"] += 1
                scope["strict_ready"] += s["ready"]
                strict.append(values)
                ready.append(s["ready"])
                bindings.append(active)
            else:
                for goal in GOALS:
                    for i, j in PAIRS:
                        for metric in ("stock", "turnover", "fee", "shift", "free"):
                            delta = values[goal, i, metric] - values[goal, j, metric]
                            sign = "positive" if delta > 0 else "negative" if delta < 0 else "zero"
                            late[goal, i, j, metric, sign] += 1
        verify(scope["signals"] == 300 and len(strict) == 270, "Неполная календарная поддержка")
        structures, comparisons, reserves, captured = tables(strict, ready, bindings)
    except StudyStop as error:
        status, reason = "STOP", str(error)
    except (FileNotFoundError, KeyError):
        status, reason = "UNKNOWN", "Отсутствует обязательный файл или поле разрешенного потока"
    except (ValueError, ArithmeticError, RuntimeError, OSError):
        status, reason = "STOP", "Ошибка чтения, проверки входов или численного расчета"

    summary = dict(scope=scope, status=status)
    if status == "OK":
        write_csv(output / "structure.csv", structures)
        write_csv(output / "comparison.csv", comparisons)
        write_csv(output / "reserve.csv", reserves)
        chapter = section(scope, structures, comparisons, reserves, captured)
        summary["strict"] = dict(through=feed.STRICT_END, captured_pct=captured)
        summary["late"] = [
            dict(target=goal, comparison=f"{i}-{j}", metric=metric,
                 **{s: late[goal, i, j, metric, s] for s in ("positive", "zero", "negative")})
            for goal in GOALS for i, j in PAIRS for metric in ("stock", "turnover", "fee", "shift", "free")
        ]
    else:
        summary["reason"] = reason
        chapter = f"# Ограничение покупок при задержке выручки\n\n{status} - {reason}\n"
    (output / "section.md").write_text(chapter, encoding="utf-8")
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    return status


if __name__ == "__main__":
    repo, destination, data = map(Path, sys.argv[1:])
    if not (repo / "research/hq_reviews/r138/CONTRACT.md").is_file():
        raise SystemExit("Нужен корень копии R138")
    print(run(data, destination))
