"""Границы стресса и вложений на общем календаре H, B и M"""

from collections import Counter
import csv
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import compare, feed
from publication import MIN_SUPPORT, disclose


SIGNAL = ("book", "day", "end", "ready", "history", "x", "c", "e", "due", "remaining",
          "cap", "guard", "wipe", "status", "edge")
LEVELS = (0, 1, 2)
SAMPLES = ("all", "active")
SUPPORT = Fraction(1, 10 ** 10)
OLD_FEE = Fraction(3, 10000)
METRICS = (
    "cap", "wipe", "full_cut", *(f"stock_{k}" for k in LEVELS),
    *(f"returned_{k}" for k in LEVELS), *(f"cut_{k}" for k in LEVELS),
    "drop_01", "drop_12", *(f"edge_{k}" for k in LEVELS), "edge_drop_01", "edge_drop_12",
)


class StudyStop(ValueError):
    """Причина остановки для открытой сводки"""


def verify(ok, reason):
    if not ok:
        raise StudyStop(reason)


def edge_category(edge):
    if edge is None:
        return "no_at_zero"
    if edge < feed.SHOCK:
        return "below_25"
    return "at_25" if edge == feed.SHOCK else "above_25"


def prior_cut_difference(row):
    """Доказать ненулевую разность с R145 при 3 б.п. без старого расчета плана"""
    raw = sum(row["x"], feed.ZERO)
    if not raw or row["wipe"] is None:
        return False
    wipe = row["wipe"]
    target = raw - row["cap"]["stock"] + wipe["stock"]
    due = max(row["due"], row["remaining"])
    turnover = wipe["buys"] + wipe["sells"]
    weight = max(row["x"]) / raw

    def margin(stock, cost):
        equity = 1 - cost
        return min(equity - stock - due, equity / 10 - weight * stock, 4 * equity / 5 - stock)

    above, below = target + 2 * SUPPORT, target - 2 * SUPPORT
    # Изменение суммарного номинала ограничивает изменение оборота вдоль исходных пропорций
    worst = OLD_FEE * (turnover + abs(above - wipe["stock"]))
    best = OLD_FEE * max(feed.ZERO, turnover - abs(below - wipe["stock"]))
    return (above <= raw and margin(above, worst) >= 0) or (below > 0 and margin(below, best) < 0)


def measure(row):
    plans = tuple(compare(row, k) for k in LEVELS)
    rank = {"STOP": 0, "CUT": 1, "FULL": 2}
    for p in plans:
        edge = p["edge"]
        verify(edge is None or feed.ZERO <= edge <= feed.ONE, "Обратная граница вне диапазона")
        verify((edge is not None and edge >= feed.SHOCK) == (p["status"] == "FULL"),
               "Допуск не совпадает с обратной границей")
    for a, b in zip(plans, plans[1:]):
        verify(rank[a["status"]] >= rank[b["status"]] and
               (b["edge"] is None or a["edge"] is not None and a["edge"] >= b["edge"]),
               "Рост числа обнулений ослабил ограничение")
        verify(b["stock"] is None or (a["stock"] is not None and a["stock"] >= b["stock"]),
               "Вложения выросли при большем числе обнулений")
    values = dict.fromkeys(METRICS)
    if all(p["edge"] is not None for p in plans):
        e0, e1, e2 = (p["edge"] for p in plans)
        values.update(edge_0=e0, edge_1=e1, edge_2=e2, edge_drop_01=e0 - e1, edge_drop_12=e1 - e2)
    if row["wipe"] is not None:
        verify(all(p["stock"] is not None and p["stock"] >= row["wipe"]["stock"] for p in plans),
               "Защита первого месяца строже полной потери")
        cap, wipe = row["cap"]["stock"], row["wipe"]["stock"]
        values.update(cap=cap, wipe=wipe, full_cut=cap - wipe)
        for k, p in zip(LEVELS, plans, strict=True):
            stock = p["stock"]
            values.update({f"stock_{k}": stock, f"returned_{k}": stock - wipe, f"cut_{k}": cap - stock})
        values.update(drop_01=plans[0]["stock"] - plans[1]["stock"],
                      drop_12=plans[1]["stock"] - plans[2]["stock"])
    return plans, values


def scopes(rows):
    by_book = {book: tuple(row for row in rows if row["book"] == book) for book in feed.BOOKS}
    keys = tuple((r["day"], r["end"], r["ready"]) for r in by_book["H"])
    verify(len(rows) == 810 and len(keys) == 270 and len({d for d, _, _ in keys}) == 270
           and sum(flag for _, _, flag in keys) == 205, "Нарушена общая календарная поддержка")
    verify(all(tuple((r["day"], r["end"], r["ready"]) for r in one) == keys for one in by_book.values()),
           "Календари трех счетов расходятся")
    return by_book, tuple(flag for _, _, flag in keys)


def table(rows):
    by_book, ready = scopes(rows)
    counts, share, columns, originals, known, earlier = [], [], {}, {}, [], {}
    for book, book_rows in by_book.items():
        results = tuple(measure(r) for r in book_rows)
        earlier[book] = sum(prior_cut_difference(r) for r in book_rows)
        known.append(tuple(r["cap"]["stock"] for r in book_rows))
        known.append(tuple(sum(r["x"], feed.ZERO) for r in book_rows))
        known.append(tuple(r["wipe"]["stock"] if r["wipe"] is not None else feed.ZERO for r in book_rows))
        for sample in SAMPLES:
            mask = ready if sample == "active" else (True,) * len(ready)
            for k in LEVELS:
                counters = Counter(dict.fromkeys(("no_at_zero", "below_25", "at_25", "above_25",
                                                  "full", "cut", "stop", "cap_positive", "full_positive",
                                                  "empty_remainder", "empty_no_at_zero"), 0))
                for r, (plans, _), selected in zip(book_rows, results, mask, strict=True):
                    if not selected:
                        continue
                    p = plans[k]
                    edge = p["edge"]
                    counters[edge_category(edge)] += 1
                    counters[p["status"].lower()] += 1
                    positive = r["cap"]["stock"] > 0
                    empty = not positive or sum(x > 0 for x in r["x"]) <= k
                    counters["cap_positive"] += int(positive)
                    counters["full_positive"] += int(positive and p["status"] == "FULL")
                    counters["empty_remainder"] += int(empty)
                    counters["empty_no_at_zero"] += int(empty and edge is None)
                counts.append(dict(book=book, sample=sample, k=k, n=sum(mask), **counters))
            for metric in METRICS:
                key = book, sample, metric
                observed = tuple(v[metric] if selected else None for (_, v), selected in
                                 zip(results, mask, strict=True))
                n = sum(v is not None for v in observed)
                factor = Fraction(len(ready), n) if n else feed.ZERO
                columns[key] = tuple(float(v * factor) if v is not None else 0.0 for v in observed)
                originals[key] = observed, n

    # Не раскрывать связанное со старыми сводками разложение при недоказанной опоре
    safe_candidates = {
        key: vector for key, vector in columns.items()
        if key[2].startswith("edge") or (
            earlier[key[0]] >= MIN_SUPPORT and originals[key[0], "all", "full_cut"][1] == len(ready)
        )
    }
    visible = disclose(safe_candidates, known, ready) if safe_candidates else set()
    amounts = []
    means = {}
    for key, (observed, n) in originals.items():
        book, sample, metric = key
        nonzero = sum(v is not None and abs(v) > SUPPORT for v in observed)
        amount = sum((v for v in observed if v is not None), feed.ZERO) / n if n else None
        value = f"{float(100 * amount):.6f}" if key in visible and nonzero >= MIN_SUPPORT else (
            "UNKNOWN" if not n else "WITHHELD"
        )
        if value not in ("UNKNOWN", "WITHHELD"):
            means[key] = amount
        unit = "%" if metric in ("cap", "wipe", "stock_0", "stock_1", "stock_2", "edge_0", "edge_1", "edge_2") else "п.п."
        amounts.append(dict(book=book, sample=sample, metric=metric, n=n, nonzero=nonzero,
                            unit=unit, mean=value))
    for book in feed.BOOKS:
        for sample in SAMPLES:
            baseline = means.get((book, sample, "full_cut"))
            for k in LEVELS:
                kept = means.get((book, sample, f"cut_{k}"))
                portion = f"{float(100 * kept / baseline):.6f}" if baseline and kept is not None else "WITHHELD"
                share.append(dict(book=book, sample=sample, k=k, original_cut_pct=portion))
    return counts, amounts, share, earlier


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def section(counts, amounts, shares):
    def ru(value):
        return "ограничено" if value in ("WITHHELD", "UNKNOWN") else value.replace(".", ",")

    active = {(r["book"], r["k"]): r for r in counts if r["sample"] == "active"}
    full = [active[book, 1]["full_positive"] for book in feed.BOOKS]
    endpoints = [sum(active[book, k]["full_positive"] for book in feed.BOOKS) for k in LEVELS]
    no_zero = sum(active[book, 1]["no_at_zero"] for book in feed.BOOKS)
    range_text = ", ".join(f"{book} - {n}" for book, n in zip(feed.BOOKS, full, strict=True))
    n = sum(active[book, 1]["cap_positive"] for book in feed.BOOKS)
    counts_text, size_text, drop_text = [], [], []
    by_amount = {(r["book"], r["sample"], r["metric"]): r for r in amounts}
    by_share = {(r["book"], r["sample"], r["k"]): r["original_cut_pct"] for r in shares}
    for r in counts:
        cells = (r["book"], "с выбором" if r["sample"] == "active" else "все", r["k"], r["n"],
                 r["no_at_zero"], r["below_25"], r["at_25"], r["above_25"], r["full"], r["cut"], r["stop"])
        counts_text.append("| " + " | ".join(map(str, cells)) + " |")
    for book in feed.BOOKS:
        for k in LEVELS:
            row = by_amount[book, "active", f"stock_{k}"]
            cells = (book, k, row["n"], ru(row["mean"]),
                     ru(by_amount[book, "active", f"returned_{k}"]["mean"]),
                     ru(by_amount[book, "active", f"cut_{k}"]["mean"]),
                     ru(by_share[book, "active", k]))
            size_text.append("| " + " | ".join(map(str, cells)) + " |")
        cells = (book, *(ru(by_amount[book, "active", metric]["mean"])
                         for metric in ("drop_01", "drop_12", "edge_drop_01", "edge_drop_12")))
        drop_text.append("| " + " | ".join(cells) + " |")

    def public_range(keys):
        if all(v not in ("WITHHELD", "UNKNOWN") for v in keys):
            values = list(map(Decimal, keys))
            return f"от {ru(f'{min(values):.2f}')} до {ru(f'{max(values):.2f}')}"
        return None

    stocks = public_range([by_amount[book, "active", "stock_1"]["mean"] for book in feed.BOOKS])
    restored = public_range([by_amount[book, "active", "returned_1"]["mean"] for book in feed.BOOKS])
    left = public_range([by_share[book, "active", 1] for book in feed.BOOKS])
    amounts_note = ""
    if stocks and restored and left:
        amounts_note = (
            f"При k = 1 среднее вложение составляет {stocks}% входящего капитала по трем счетам. "
            f"Относительно полной потери возвращается {restored} п.п. капитала. "
            f"При этом сохраняется {left}% сокращения, требовавшегося при полной потере"
        )

    return f"""# Защита при обнулении крупнейших позиций

При потере одной крупнейшей позиции и снижении остальных на 25% проходят без сокращения {sum(full)} из {n} положительных исходных планов на 205 датах с выбором акций ({range_text})

На каждом из 270 сигналов H, B и M оценены раздельно из их прежнего состояния. Исходный пакет уже учитывает потолки 10% на выпуск и 80% на акции после расходов. Комиссия при текущих сделках и при следующем выходе равна 10 б.п. на сторону, исполнение по отметке. Горизонты в модели привязаны к прежним стартам. Последующая наблюдаемая оценка в расчет допуска не входит

## Какое падение выдерживает исходный план

При k обнулениях остаются бумаги суммарной стоимостью T после исключения k крупнейших. При снижении остальных на m их наименьшая стоимость равна (1 − m)T. Сначала прибавляем ее к кассе b для срока D₁. Для остальных сроков D₂ учитываем чистую сумму после продажи выживших бумаг с комиссией z

Требуемая стоимость до продажи L равна максимуму нуля, D₁ − b и (D₂ − b)/(1 − z). Если T > 0 и L ≤ T, граница равна 1 − L/T. При T = 0 касса сама покрывает обязательства и граница равна 100%, либо защита невозможна уже при m = 0. Значение ровно 25% допустимо. Расходы следующего выхода относятся только к D₂

| Счет | Даты | k | Всего | Нет уже при m = 0 | Ниже 25% | Ровно 25% | Выше 25% | Полный план при 25% | Сокращение | STOP |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
{chr(10).join(counts_text)}

Без обнулений при 25% проходят {endpoints[0]} положительных планов, при одном обнулении - {endpoints[1]}, при двух - {endpoints[2]}. При одной потере {no_zero} активных планов нарушают границу даже без снижения остальных акций. Это счетчики планов на общем календаре. Невозможность сохранить исходный пакет и отказ после поиска допустимого сокращения учтены в разных столбцах

При увеличении k стоимость T уменьшается, поэтому обе левые части условий защиты при заданном m могут только уменьшиться. Это сужает набор допустимых масштабов. Денежные планы выделены счетчиками исходных пакетов с положительной акционной частью

## Сколько можно оставить в акциях

При m = 25% сравниваем максимальные пропорциональные планы с полной потерей акций при том же тарифе. В таблице общий набор допустимых состояний для трех k и полной потери на датах с выбором акций. Сокращение считается от исходного плана после обычных лимитов. Доля оставшегося сокращения - отношение двух сумм сокращений на тех же состояниях

| Счет | k | Общих состояний | Акции, % капитала | Возвращено к полной потере, п.п. | Сокращение от исходного плана, п.п. | Сохраняется от прежнего сокращения, % |
|---|---:|---:|---:|---:|---:|---:|
{chr(10).join(size_text)}

{amounts_note}

| Счет | Снижение вложения 0→1, п.п. | Снижение вложения 1→2, п.п. | Снижение предельного падения 0→1, п.п. | Снижение предельного падения 1→2, п.п. |
|---|---:|---:|---:|---:|
{chr(10).join(drop_text)}

Разности предельного падения усреднены по общим активным датам, когда граница определена для всех трех k. Пропущенные при STOP планы и неопределенные обратные границы учитываются отдельно. Полный календарь и поддержка средних приведены в таблицах

## Вымышленный пример

При входящем капитале 100 000 USD и покупке восьми бумаг по 9 000 USD текущая комиссия равна 72 USD, остаток денег 27 928 USD. Пусть ближайшего срока пока нет, а для остальных требуется 75 000 USD. При комиссии выхода 10 б.п. граница падения остальных бумаг составляет около 34,56% при k = 0, 25,21% при k = 1 и 12,74% при k = 2. Поэтому при заданных 25% одно полное обнуление еще допустимо, два уже требуют сокращения

Это гарантия при заданном стрессе первого месяца и возможность ликвидации после ближайшей оценки. Вероятность сценария, годовой VaR и результат новой непрерывной стратегии требуют отдельных расчетов

[Пороги и допуски](counts.csv), [агрегаты вложений и границ](amounts.csv), [доли сокращения](shares.csv)
"""


def run(data, output):
    output.mkdir()
    scope, reason = {}, None
    status = "OK"
    try:
        rows = tuple({key: r[key] for key in SIGNAL} for r in feed.walk(data))
        scope = feed.scope(rows)
        counts, amounts, shares, prior = table(rows)
    except StudyStop as error:
        status, reason = "STOP", str(error)
    except (FileNotFoundError, KeyError):
        status, reason = "UNKNOWN", "Отсутствует обязательный файл или поле разрешенного потока"
    except (ValueError, StopIteration, ArithmeticError, RuntimeError, OSError):
        status, reason = "STOP", "Ошибка календаря, входа или точных границ"
    summary = dict(scope=scope, status=status)
    if status == "OK":
        write_csv(output / "counts.csv", counts)
        write_csv(output / "amounts.csv", amounts)
        write_csv(output / "shares.csv", shares)
        summary.update(counts=counts, prior_cut_difference_support=prior, annual_var="UNKNOWN")
        chapter = section(counts, amounts, shares)
    else:
        summary["reason"] = reason
        chapter = f"# Защита при обнулении крупнейших позиций\n\n{status} - {reason}\n"
    (output / "section.md").write_text(chapter, encoding="utf-8")
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    return status


if __name__ == "__main__":
    repo, destination, data = map(Path, sys.argv[1:])
    if not (repo / "research/hq_reviews/r146/CONTRACT.md").is_file():
        raise SystemExit("Нужен корень копии R146")
    print(run(data, destination))
