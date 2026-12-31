"""Парные ошибки сохраненных прогнозов на неизменных корзинах"""

import csv
import json
from math import fsum, isclose, isfinite
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from api import components, feed, has_stock, split, split_month
from disclosure import interval_evidence, mean_evidence, safe_group, supported

COMPONENTS = ("H_location", "H_dispersion", "B_location", "B_dispersion")
INTERVAL_BASKETS = ("E", "H", "B", "M")


def read_basket(rows, basket):
    vectors = {key: [None] * len(rows) for key in (*COMPONENTS, "score", "v_H", "v_B", "observed_loss")}
    zero = {law: 0 for law in feed.LAWS}
    cash, blocked, active = 0, 0, 0
    for i, row in enumerate(rows):
        if not row["ready"]:
            continue
        if not has_stock(row, basket):
            cash += 1
            continue
        active += 1
        h, b = (row["stats"][basket][law] for law in feed.LAWS)
        for law, values in zip(feed.LAWS, (h, b), strict=True):
            zero[law] += values["v"] == 0
        if not all(isfinite(values["v"]) and values["v"] > 0 for values in (h, b)):
            blocked += 1
            continue
        observed = feed.loss(row["y"][basket])
        error = feed.score(b["v"], observed) - feed.score(h["v"], observed)
        if not isfinite(error):
            blocked += 1
            continue
        values = (
            *components(h), *components(b), error, h["v"], b["v"], observed,
        )
        for key, value in zip(vectors, values, strict=True):
            vectors[key][i] = value
    status = "STOP" if blocked else ("OK" if active else "UNKNOWN")
    return vectors, dict(active_months=active, cash_on_active_calendar=cash, zero_forecasts=zero,
                         blocked_months=blocked, status=status)


def publish_interval(values, indices, references, result):
    result["score"] = dict(mean=None, low=None, high=None, mean_status=result["status"],
                           interval_status=result["status"])
    if result["status"] != "OK":
        return
    score = result["score"]
    score.update(mean_status="UNKNOWN", interval_status="UNKNOWN")
    try:
        estimate = feed.interval(values, block=6)
    except ValueError:
        score.update(mean_status="STOP", interval_status="STOP")
        return
    feed.require(estimate["n"] == result["active_months"], "Знаменатель оценки")
    points = [mean_evidence(values), *interval_evidence(values, indices)]
    for field, column in zip(("mean", "low", "high"), points, strict=True):
        feed.require(isclose(fsum(column), estimate[field], rel_tol=1e-11, abs_tol=1e-12), "Опора процентиля")
    score["support"] = dict(zip(("mean", "low", "high"), estimate["support"], strict=True))
    if estimate["support"][0] >= 5 and safe_group(points[:1], references):
        score.update(mean=estimate["mean"], mean_status="OK")
        references.append(points[0])
        if min(estimate["support"][1:]) >= 5 and safe_group(points[1:], references):
            score.update(low=estimate["low"], high=estimate["high"], interval_status="OK")
            references.extend(points[1:])


def release_components(vectors, references, result):
    result["components_bp"] = dict.fromkeys(COMPONENTS)
    result["components_status"] = result["status"]
    if result["status"] != "OK":
        return
    n = result["active_months"]
    columns = [mean_evidence(vectors[key]) for key in COMPONENTS]
    result["components_status"] = "UNKNOWN"
    if all(supported(n * col) for col in columns) and safe_group(columns, references):
        result["components_status"] = "OK"
        result["components_bp"] = {key: 10000 * fsum(col) for key, col in zip(COMPONENTS, columns, strict=True)}
        references.extend(columns)


def release_split(rows, e, references, result):
    result["split"] = dict(mean_part=None, dispersion_part=None, stopped_months=0, status=result["status"])
    if result["status"] != "OK":
        return
    pairs = [None] * len(rows)
    stopped = 0
    for i, row in enumerate(rows):
        observed_loss = e["observed_loss"][i]
        if observed_loss is not None:
            h, b = (row["stats"]["E"][law] for law in feed.LAWS)
            pairs[i] = split_month(h, b, observed_loss)
            stopped += pairs[i] is None
    out = result["split"]
    out["stopped_months"] = stopped
    if stopped:
        out["status"] = "STOP"
        return
    answer = split(rows)
    n = result["active_months"]
    raw = [[pair[i] if pair is not None else None for pair in pairs] for i in range(2)]
    contributions = [mean_evidence(column) for column in raw]
    main = mean_evidence(e["score"])
    feed.require(
        all(isclose(fsum(col), answer[key], rel_tol=1e-11, abs_tol=1e-12)
            for key, col in zip(("mean_part", "dispersion_part"), contributions, strict=True))
        and np.allclose(main, sum(contributions), rtol=1e-11, atol=1e-13),
        "Тождество разложения",
    )
    out["status"] = "UNKNOWN"
    if all(supported(n * col) for col in contributions) and safe_group(contributions, references):
        out.update(**answer, status="OK")
        references.extend(contributions)


def summarize(rows):
    feed.require(
        [(r["day"], r["end"]) for r in rows] == list(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))
        and sum(r["ready"] for r in rows) == 205, "Календарь",
    )
    inputs = {basket: read_basket(rows, basket) for basket in feed.BASKETS}
    results = {basket: result for basket, (_, result) in inputs.items()}
    e, e_result = inputs["E"]
    indices = feed.block_indices(len(rows), 6)
    references = [np.full(len(rows), 1 / len(rows))]
    if e_result["status"] == "OK":
        # Учитываем предусмотренные для E соседние оценки прогноза и исхода
        for key in ("v_H", "v_B", "observed_loss"):
            col = mean_evidence(e[key])
            if supported(e_result["active_months"] * col):
                references.append(col)
    for basket in INTERVAL_BASKETS:
        vectors, result = inputs[basket]
        publish_interval(vectors["score"], indices, references, result)
    release_split(rows, e, references, e_result)
    for vectors, result in inputs.values():
        release_components(vectors, references, result)
    return dict(
        scope=dict(months=len(rows), active_months=205, cash_months=len(rows) - 205),
        block_months=6,
        baskets=results,
    )


def fmt(value, status="UNKNOWN", decimals=3):
    return status if value is None else f"{value:+.{decimals}f}".replace(".", ",")


def section(summary):
    baskets = summary["baskets"]
    e = baskets["E"]
    main = e["score"]
    attribution = e["split"]
    low, high = main["low"], main["high"]
    if low is None:
        conclusion = "Сравнение прогнозов на E остается " + main["interval_status"]
    elif high < 0:
        conclusion = "На E верхняя граница интервала ниже нуля, поэтому B улучшает прогноз по заданному критерию"
    elif low > 0:
        conclusion = "На E нижняя граница интервала выше нуля, поэтому исторический прогноз дает меньшую ошибку"
    else:
        conclusion = "Интервал на E включает ноль, преимущество прогнозов остается неопределенным"
    lines = []
    for basket in INTERVAL_BASKETS:
        r = baskets[basket]
        s = r["score"]
        lines.append(
            f"| {basket} | {r['active_months']} | {r['cash_on_active_calendar']} | "
            f"{fmt(s['mean'], s['mean_status'])} | {fmt(s['low'], s['interval_status'])} | "
            f"{fmt(s['high'], s['interval_status'])} |"
        )
    moments = [
        f"| {basket} | " + " | ".join(fmt(r["components_bp"][key], r["components_status"]) for key in COMPONENTS) + " |"
        for basket, r in baskets.items()
    ]
    transfer = [baskets[k]["score"] for k in ("H", "B", "M")]
    transfer_finding = (
        "На фиксированных весах H, B и M все три интервала включают ноль. "
        "Точечная разность отрицательна на H и B и положительна на M"
        if all(r["low"] is not None and r["low"] <= 0 <= r["high"] for r in transfer)
        and transfer[0]["mean"] < 0 and transfer[1]["mean"] < 0 and transfer[2]["mean"] > 0 else ""
    )
    higher_j = all(
        r["components_status"] == "OK" and r["components_bp"]["B_dispersion"] > r["components_bp"]["H_dispersion"]
        for r in baskets.values()
    )
    return "\n".join([
        "# Что в ошибке прогноза связано со средним и разбросом",
        "",
        "Для месячного прироста Y поправка L(Y) = Y − ln(1 + Y) измеряет разницу между простым и логарифмическим приростами. Неравенство ln(1 + y) ≤ y дает L(y) ≥ 0 и, в частности, L(μ) ≥ 0. Средняя поправка v раскладывается на L(μ) и J = ln(1 + μ) − E[ln(1 + Y)] при μ = E[Y]. Вогнутость логарифма дает J ≥ 0",
        "",
        "Если Z = (Y − μ)/(1 + μ), то E[Z] = 0 и J = E[L(Z)]. Это потеря логарифма от разброса относительно среднего множителя 1 + μ. Лишь при малых относительных отклонениях J приближается половиной дисперсии Z. Например, у вымышленных распределений с равными вероятностями −20% и +20% и с вероятностями 20% для −40% и 80% для +10% среднее равно нулю и дисперсия одинакова. Значения J различаются и составляют 204,11 и 259,17 б.п. соответственно. Один исход месяца дает наблюдаемое L, тогда как J относится к распределению",
        "",
        "## Разность ошибок и вклад двух компонент",
        "",
        "Корзина E состоит из равных весов J16 при общей доле акций 80%, HALF использует те же бумаги при 40%. Сравниваем S(B) − S(H) по одному фактическому исходу и одинаковым весам. Отрицательная разность означает меньшую ошибку бустинга. На E по очереди подставляем L(μ) и J бустинга в исторический прогноз, затем меняем порядок. Вклад каждого члена - среднее двух изменений S при его замене. При неположительном промежуточном прогнозе разложение останавливается",
        "",
        "Если Sₐᵦ = S(L(μₐ) + Jᵦ, l), то вклад среднего равен [(Sᴮᴴ − Sᴴᴴ) + (Sᴮᴮ − Sᴴᴮ)]/2. Вклад разброса равен [(Sᴴᴮ − Sᴴᴴ) + (Sᴮᴮ − Sᴮᴴ)]/2. Сумма равна Sᴮᴮ − Sᴴᴴ на каждом активном месяце",
        "",
        f"На E вклад изменения L(μ) составляет {fmt(attribution['mean_part'], attribution['status'])}, "
        f"вклад J составляет {fmt(attribution['dispersion_part'], attribution['status'])}. {conclusion}",
        "",
        "| Корзина | Активных месяцев | Денежных среди 205 | B минус H | Нижняя 95% | Верхняя 95% |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
        *lines,
        "",
        "Интервалы используют парные шестимесячные блоки по календарю 270 переходов, включая 65 денежных месяцев. В каждом повторе знаменатель равен числу попавших в него активных месяцев. Денежная корзина имеет L = 0 тождественно. При нулевом прогнозе на ненулевой позиции оценка S получает STOP. UNKNOWN отмечает величину с недостаточной опорой для публикации",
        "",
        *([transfer_finding, ""] if transfer_finding else []),
        "",
        "| Корзина | H, L(μ), б.п. | H, J, б.п. | B, L(μ), б.п. | B, J, б.п. |",
        "| --- | ---: | ---: | ---: | ---: |",
        *moments,
        "",
        *(["Оценка J у бустинга выше на всех пяти корзинах, включая обе доли равновесной корзины", ""]
          if higher_j else []),
        "Для каждой корзины сначала раскладывается прогноз каждого месяца, затем усредняются его части. H, B и M в строках таблиц обозначают фиксированные портфельные веса, а в заголовках прогнозов H и B - два источника сценариев. Сравнения на H, B и M вторичны и показывают переносимость оценки на прежние структуры. Прикладной выбор между 40% и 80% фиксирует среднее H и меняет только v. Оценка S безразмерна и относится к качеству поправки на данных разработки США. Изменение чистого роста после затрат измеряется в отдельном сравнении",
    ]) + "\n"


def write(output, summary):
    output.mkdir()
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(summary), encoding="utf-8")
    rows = []
    for basket, r in summary["baskets"].items():
        scores = r.get("score", {})
        split_result = r.get("split", {})
        rows.append(dict(
            basket=basket, active_months=r["active_months"], cash_on_active_calendar=r["cash_on_active_calendar"],
            zero_H=r["zero_forecasts"]["H"], zero_B=r["zero_forecasts"]["B"], blocked_months=r["blocked_months"],
            mean_score=scores.get("mean"), low_score=scores.get("low"), high_score=scores.get("high"),
            mean_status=scores.get("mean_status", "OUT_OF_SCOPE"),
            interval_status=scores.get("interval_status", "OUT_OF_SCOPE"),
            mean_part=split_result.get("mean_part"), dispersion_part=split_result.get("dispersion_part"),
            split_status=split_result.get("status", "OUT_OF_SCOPE"),
            **r["components_bp"], components_status=r["components_status"],
        ))
    with (output / "comparison.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    root, output, data = map(Path, sys.argv[1:])
    feed.require(root.resolve() == HERE.parents[4], "Корень копии")
    write(output, summarize(tuple(feed.walk(data))))
