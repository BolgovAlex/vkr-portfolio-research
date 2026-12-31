"""Последовательная оценка Ridge и разовых переводов на сохраненном H"""

import csv
import json
import sys
from collections import Counter
from math import fsum
from pathlib import Path
from statistics import median

import numpy as np
from threadpoolctl import threadpool_limits

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r135 import feed
from r135.results.sol_1 import api, diagnostics as diag


UNKNOWN = "UNKNOWN"
WITHHELD = "WITHHELD"
MIN_PUBLIC = 3
MAX_FITS = 235
PERIODS = ("STRICT", "LATE", "FULL")
MASKS = ("PAIR", "ALL_FOUR")
SIDES = ("positive", "negative", "ties")
RANK_SUMS = ("ridge_rho", "control_rho", "delta_rho", "ridge_quarter", "control_quarter", "delta_quarter")
MOVE_STATUS = ("NOT_READY", "WARMUP", "CONSTANT_SCORE", "NO_FEASIBLE_PAIR", "NO_POSITIVE_GAP", "MOVED")


def study(root, *, source=feed, through=None):
    """Фиксировать прогноз в callback и оценивать только выданные строки"""
    through = through or source.DAYS[-1]
    expected_days = source.DAYS[:source.DAYS.index(through) + 1]
    waiting = {}
    rows, events = [], []
    calls = 0
    signal_date = None

    def predict(s):
        nonlocal calls, signal_date
        signal_date = s["day"]
        if s["rank_ok"]:
            if calls >= MAX_FITS:
                raise api.Invalid("RIDGE_BUDGET")
            calls += 1
        scores, model = api.estimate(s)
        waiting[signal_date] = model
        return scores

    flow = iter(source.walk(root, predict, through=through))
    for day in expected_days:
        try:
            row = next(flow)
            if row["day"] != day or row["end"] <= day or (rows and rows[-1]["end"] != day):
                raise api.Invalid("CALENDAR")
            if type(row["ready"]) is not bool or any(
                type(row[name]) is not bool or (row[name] and not row["ready"])
                for name in ("rank_ok", "link_ok")
            ):
                raise api.Invalid("ADMISSION")
            model = waiting.pop(day)
            if (model is not None) != row["rank_ok"]:
                raise api.Invalid("PREDICTION_STATE")
            transfer = diag.transfer(row)
            rank = diag.rankings(row["scores"], row["actual"]) if row["rank_ok"] else None
        except api.Invalid as exc:
            events.append({"day": signal_date, "expected_row": day, "status": "STOP", "reason": str(exc)})
            break
        except OSError:
            events.append({"day": signal_date, "expected_row": day, "status": UNKNOWN, "reason": "INPUT_UNAVAILABLE"})
            break
        except (ValueError, KeyError, TypeError, ArithmeticError, EOFError, StopIteration):
            events.append({"day": signal_date, "expected_row": day, "status": "STOP", "reason": "FLOW_OR_DATA"})
            break

        rows.append({
            **{name: row[name] for name in ("day", "end", "ready", "rank_ok", "link_ok")},
            "rank": rank, "transfer": transfer, "model": model,
        })
    return rows, events, calls


def paired(rows, control, mask):
    result = []
    for row in rows:
        if row["rank"] is None:
            continue
        scores = row["rank"]["metrics"]
        if mask == "ALL_FOUR" and len(scores) != len(diag.METHODS):
            continue
        diff = diag.differences(scores, control)
        if diff is not None:
            result.append((row["end"], diff))
    return result


def directions(values):
    counts = Counter(diag.sign(v) for v in values)
    return dict(zip(SIDES, (counts[1], counts[-1], counts[0]), strict=True))


def mean(values):
    return fsum(values) / len(values) if values else None


def forecast_coverage(rows):
    comparable = [r["rank"] for r in rows if r["rank"] is not None]
    status = Counter(r["support"] for r in comparable)
    learned = [r["model"] for r in rows if r["model"] is not None]
    return {
        "signals": len(rows),
        "ready": sum(r["ready"] for r in rows),
        "rank_ok": len(comparable),
        "link_ok": sum(r["link_ok"] for r in rows),
        "complete_nonconstant_actual": status["COMPLETE"],
        "incomplete": status["INCOMPLETE"],
        "missing_assets": sum(r["missing_assets"] for r in comparable),
        "constant_actual": status["CONSTANT_ACTUAL"],
        "constant_scores": {name: sum(r["constants"][name] for r in comparable) for name in diag.METHODS},
        "all_four_support": sum(len(r["metrics"]) == len(diag.METHODS) for r in comparable),
        "train_months_min": min((m.months for m in learned), default=None),
        "train_months_median": median(m.months for m in learned) if len(learned) >= MIN_PUBLIC else None,
        "train_months_max": max((m.months for m in learned), default=None),
        "train_rows_min": min((m.observations for m in learned), default=None),
        "train_rows_max": max((m.observations for m in learned), default=None),
    }


def compare_rollup(values, available, publish):
    items = [item for _, item in values]
    n = len(items)
    rho_counts = directions([value["rho_direction"] for value in items])
    quarter_counts = directions([value["delta_quarter"] for value in items])
    status = "OK" if publish and n >= MIN_PUBLIC else WITHHELD if n else UNKNOWN
    amounts = {}
    for key in RANK_SUMS:
        multiplier = 10_000 if "quarter" in key else 1
        amounts["mean_" + key + ("_bp" if "quarter" in key else "")] = (
            multiplier * mean([row[key] for row in items]) if status == "OK" else status
        )
    return {
        "status": status, "rank_ok": available, "support": n,
        **{"rho_" + key: rho_counts[key] for key in SIDES},
        **{"quarter_" + key: quarter_counts[key] for key in SIDES},
        **amounts,
    }


def yearly(values, years, period, control):
    by_year = {year: [] for year in years}
    for day, item in values:
        by_year[day[:4]].append(item)
    rows, without = [], []
    for year, selected in by_year.items():
        enough = len(selected) >= MIN_PUBLIC
        rho_direction = diag.sign(mean([r["delta_rho"] for r in selected])) if enough else WITHHELD if selected else UNKNOWN
        q_direction = diag.sign(mean([r["delta_quarter"] for r in selected])) if enough else WITHHELD if selected else UNKNOWN
        rows.append({
            "period": period, "year": year, "contrast": f"ridge-{control}", "support": len(selected),
            "rho_direction": rho_direction, "quarter_direction": q_direction,
        })
        other = [item for day, item in values if day[:4] != year]
        if enough and len(other) >= MIN_PUBLIC:
            without.append(mean([item["delta_rho"] for item in other]))
    eligible = [r for r in rows if isinstance(r["rho_direction"], int)]
    return rows, {
        "years_with_support": len(eligible),
        "rho_years": directions([r["rho_direction"] for r in eligible]),
        "quarter_years": directions([r["quarter_direction"] for r in eligible]),
        "years_excluded_one_at_a_time": len(without),
        "rho_without_year_min": min(without) if len(without) >= MIN_PUBLIC else None,
        "rho_without_year_max": max(without) if len(without) >= MIN_PUBLIC else None,
        "rho_without_year_signs": directions(without),
    }


def transfers(rows):
    values = [row["transfer"] for row in rows]
    statuses = Counter(r["status"] for r in values)
    forecast = [r for r in values if r["status"] not in ("NOT_READY", "WARMUP")]
    moved = [r for r in forecast if r["status"] == "MOVED"]
    limits = Counter(label for r in moved for label in r["constraints"])
    n = len(moved)
    return {
        "signals": len(values), "forecast": len(forecast), "no_move_with_forecast": len(forecast) - n,
        **{key.lower(): statuses[key] for key in MOVE_STATUS},
        "moved_share": n / len(forecast) if forecast else UNKNOWN,
        "d_at_most_1e_10": sum(r["d"] <= feed.TOL for r in moved),
        "moved_median_bp": 10_000 * median(r["d"] for r in moved) if n >= MIN_PUBLIC else WITHHELD if n else UNKNOWN,
        "moved_mean_bp": 10_000 * mean([r["d"] for r in moved]) if n >= MIN_PUBLIC else WITHHELD if n else UNKNOWN,
        "score_ties": sum(r["score_ties"] for r in forecast),
        "selected_gap_ties": sum(r["best_gap_ties"] > 0 for r in moved),
        "more_than_one_binding_limit": sum(len(r["constraints"]) > 1 for r in moved),
        **{key.lower(): limits[key] for key in diag.CONSTRAINTS},
        **{f"max_{key}": max((r[key] for r in moved), default=None)
           for key in ("stock_error", "turnover_error", "cap_excess")},
    }


def coefficients(rows, period):
    models = [r["model"] for r in rows if r["model"] is not None]
    result = []
    for i, label in enumerate((*feed.FIELDS, "intercept")):
        values = [m.intercept if label == "intercept" else float(m.slope[i]) for m in models]
        quantiles = np.quantile(values, [0.25, 0.5, 0.75]) if len(values) >= MIN_PUBLIC else (None,) * 3
        result.append({
            "period": period, "feature": label, "models": len(models),
            "q25": quantiles[0], "median": quantiles[1], "q75": quantiles[2],
            "median_absolute": median(map(abs, values)) if len(values) >= MIN_PUBLIC else None,
            **directions(values),
        })
    return result


def report(rows, events, fits, *, strict_end=feed.STRICT_END):
    groups = {
        "STRICT": [row for row in rows if row["end"] <= strict_end],
        "LATE": [row for row in rows if row["end"] > strict_end],
        "FULL": rows,
    }
    coverage = {label: forecast_coverage(part) for label, part in groups.items()}
    audits = {label: transfers(part) for label, part in groups.items()}
    if any(0 < audits[label]["moved"] < MIN_PUBLIC for label in ("STRICT", "LATE")):
        audits["FULL"]["moved_mean_bp"] = audits["FULL"]["moved_median_bp"] = WITHHELD
    contrasts, yearly_rows, coefficient_rows = [], [], []
    robustness = {}
    for label, part in groups.items():
        for control in diag.CONTROLS:
            for mask in MASKS:
                items = paired(part, control, mask)
                # При редкой части полный итог не должен восстанавливать ее вычитанием
                publish = label != "FULL" or all(
                    not 0 < len(paired(groups[block], control, mask)) < MIN_PUBLIC
                    for block in ("STRICT", "LATE")
                )
                contrast = f"ridge-{control}"
                contrasts.append({
                    "period": label, "contrast": contrast, "mask": mask,
                    **compare_rollup(items, coverage[label]["rank_ok"], publish),
                })
                if mask == "ALL_FOUR":
                    years = sorted({row["end"][:4] for row in part})
                    year_rows, robustness_point = yearly(items, years, label, control)
                    yearly_rows.extend(year_rows)
                    robustness[f"{label}/{contrast}"] = robustness_point
        coefficient_rows.extend(coefficients(part, label))

    status = "STOP" if any(r["status"] == "STOP" for r in events) else UNKNOWN if events else "OK"
    summary = {
        "status": status,
        "scope": {
            "signals": coverage["FULL"]["signals"], "ready": coverage["FULL"]["ready"],
            "strict_signals": coverage["STRICT"]["signals"], "strict_ready": coverage["STRICT"]["ready"],
            "strict_rank_ok": coverage["STRICT"]["rank_ok"], "strict_link_ok": coverage["STRICT"]["link_ok"],
        },
        "fits": fits, "coverage": coverage, "comparisons": contrasts, "annual_robustness": robustness,
        "transfers": audits, "events": events, "new_continuous_paths": 0, "economic_effect": UNKNOWN,
    }
    return {
        "summary": summary, "comparisons": contrasts, "years": yearly_rows, "coefficients": coefficient_rows,
        "transfers": [{"period": name, **values} for name, values in audits.items()],
    }


def show(value, scale=1, digits=2):
    if value in (None, UNKNOWN, WITHHELD):
        return UNKNOWN if value is None else value
    return f"{scale * value:.{digits}f}".replace(".", ",")


def section(data):
    summary = data["summary"]
    scope = summary["scope"]
    coverage = summary["coverage"]
    moves = summary["transfers"]["STRICT"]
    above_tolerance = moves["moved"] - moves["d_at_most_1e_10"]
    size = moves["moved_median_bp"]
    size_text = f"{size:.2e}" if isinstance(size, (int, float)) and 0 < size < 0.005 else show(size)
    strict_pairs = [r for r in data["comparisons"] if r["period"] == "STRICT" and r["mask"] == "ALL_FOUR"]
    directions = {r["contrast"]: r["mean_delta_rho"] for r in strict_pairs}
    strict_below_all = all(isinstance(value, (int, float)) and value < 0 for value in directions.values())
    lines = [
        "# Ранговый Ridge на сохраненных составах J16",
        "",
        f"Из {scope['strict_signals']} сигналов строгого участка {scope['strict_ready']} допущены к акциям "
        f"и {scope['strict_rank_ok']} прошли прогрев рангов. После проверки исходов и констант общая поддержка "
        f"четырех прогнозов составляет {coverage['STRICT']['all_four_support']} дат. В продолжении "
        f"поддержка составляет {coverage['LATE']['all_four_support']} дат, на всей длине "
        f"{coverage['FULL']['all_four_support']}. Неполные сечения исключены из оценки рангов. "
        f"На полной длине их {coverage['FULL']['incomplete']}, неизвестных изменений в них "
        f"{coverage['FULL']['missing_assets']}. Такие даты сохраняются в календаре переводов",
        "",
        "Ridge обучается на центрированных рангах шести полей со штрафом 1 к наклонам. "
        "Каждому зрелому месяцу соответствует единичная масса независимо от числа выпусков. "
        "На общей поддержке каждая пара использует одно и то же полное сечение и равные веса месяцев. "
        "Контроли - обратный ранг 21-сессионного моментума, среднее исторических сценариев H "
        "и среднее сценариев прежнего бустинга B. Верхняя четверть сравнивается со средней доходностью "
        "состава. На границе ничьи оставшиеся места распределяются между совпадающими прогнозами поровну",
        "",
        "| Период | Ridge минус контроль | Общих дат | Средний Спирмен Ridge | Средний Спирмен контроля | Δ Спирмена | Плюс / минус / ничья | Δ верхней четверти, б.п. |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in data["comparisons"]:
        if row["mask"] != "ALL_FOUR":
            continue
        lines.append(
            f"| {row['period']} | {row['contrast']} | {row['support']} | {show(row['mean_ridge_rho'], digits=4)} | "
            f"{show(row['mean_control_rho'], digits=4)} | {show(row['mean_delta_rho'], digits=4)} | "
            f"{row['rho_positive']} / {row['rho_negative']} / {row['rho_ties']} | {show(row['mean_delta_quarter_bp'])} |"
        )
    if strict_below_all:
        strict_boost = next(row for row in strict_pairs if row["contrast"] == "ridge-boost")
        caption = (
            f"На строгих датах Ridge уступил всем трем контролям по среднему Спирмену. "
            f"В сравнении с B средняя парная разница {show(strict_boost['mean_delta_rho'], digits=4)}, "
            f"при {strict_boost['rho_positive']} выигрышах по датам против "
            f"{strict_boost['rho_negative']} проигрышей. Верхняя четверть Ridge относительно "
            f"верхней четверти B дала разницу {show(strict_boost['mean_delta_quarter_bp'])} б.п. "
            "Частота выигрышей, средняя величина разницы и доходность верхней четверти измеряют разные свойства"
        )
        lines.extend(["", caption])
    lines.extend([
        "",
        "Фактические знаменатели каждой пары и число констант вынесены в сводки. Для проверки "
        "устойчивости по календарю сравниваем знак средней разницы по годам и диапазон при удалении "
        "одного года из уже рассчитанных вкладов. Весам и прогнозам задаются те же значения. "
        "[Парные оценки](comparisons.csv), [направления по годам](years.csv), [сводка](summary.json)",
        "",
        "На строгом участке годовые знаки и разность при исключении года распределены так",
        "",
        "| Контроль | Лет со знаком плюс / минус / ничьей | Минимум Δ без одного года | Максимум Δ без одного года |",
        "| --- | ---: | ---: | ---: |",
    ])
    for key in diag.CONTROLS:
        measure = summary["annual_robustness"][f"STRICT/ridge-{key}"]
        sides = measure["rho_years"]
        lines.append(
            f"| {key} | {sides['positive']} / {sides['negative']} / {sides['ties']} | "
            f"{show(measure['rho_without_year_min'], digits=4)} | {show(measure['rho_without_year_max'], digits=4)} |"
        )
    strict_coefs = [row for row in data["coefficients"] if row["period"] == "STRICT" and row["feature"] != "intercept"]
    coef_text = ", ".join(f"{r['feature']} {show(r['median'], digits=3)}" for r in strict_coefs)
    limits = (f"покупка донора {moves['donor_purchase']}, запас получателя {moves['recipient_cap']}, "
              f"предел 1% {moves['one_percent']}")
    lines.extend([
        "",
        f"Медианы наклонов на строгом участке составили {coef_text}. Шкала наклона - изменение "
        "прогнозного ранга на единицу входного ранга. Отдельно приведены знаки по датам, "
        "медианы модулей и межквартильные границы. [Коэффициенты](coefficients.csv)",
        "",
        "## Геометрия разового перевода",
        "",
        f"Ridge дал {moves['moved']} положительных переводов из {moves['forecast']} прогнозов "
        f"на строгом участке, или {show(moves['moved_share'], 100)}%. Медиана положительного "
        f"перевода {size_text} б.п. входящего капитала. "
        f"Число срабатываний по ограничениям - {limits}. При совпадении пределов отмечаются оба. "
        f"Прогнозов с неизмененными покупками {moves['no_move_with_forecast']}, "
        f"в том числе константа {moves['constant_score']}, отсутствие разрешенной пары "
        f"{moves['no_feasible_pair']}, отсутствие положительного разрыва {moves['no_positive_gap']}. "
        f"Ничьих оценок внутри состава {moves['score_ties']}, ничьих при максимальном улучшении "
        f"{moves['selected_gap_ties']}. Недопуск {moves['not_ready']}, прогрев {moves['warmup']}. "
        f"Сохранено {moves['d_at_most_1e_10']} положительных переводов до 10⁻¹⁰ доли. "
        f"Выше этого порога {above_tolerance} переводов на {moves['forecast']} прогнозов. [Переводы](transfers.csv)",
        "",
        *(["Среди переводов выше численного порога медиана достигает ограничения 100 б.п., "
           f"так как у {moves['one_percent']} из {above_tolerance} срабатывает предел 1% входящего капитала", ""]
          if above_tolerance > 0 and 2 * moves["one_percent"] > above_tolerance else []),
        "Каждое сравнение начинается с прежнего H. Перевод сохраняет общую долю акций, оборот "
        "и исходную комиссию. Ранговое качество и допустимый размер описывают разные свойства. "
        "Последующий счет, результат реального исполнения и преимущество на независимом окне "
        "остаются UNKNOWN",
        "",
    ])
    return "\n".join(lines)


def write(destination, data):
    destination.mkdir(parents=True, exist_ok=False)
    for key in ("comparisons", "years", "coefficients", "transfers"):
        rows = data[key] or [{"status": UNKNOWN}]
        with (destination / f"{key}.csv").open("w", encoding="utf-8", newline="") as file:
            table = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
            table.writeheader()
            table.writerows(rows)
    (destination / "summary.json").write_text(json.dumps(data["summary"], ensure_ascii=False, indent=2, allow_nan=False)
                                              + "\n", encoding="utf-8")
    (destination / "section.md").write_text(section(data), encoding="utf-8")


def main(repo, destination, root):
    if destination.exists():
        raise FileExistsError("Каталог результатов уже существует")
    with threadpool_limits(limits=1):
        output = report(*study(root))
    write(destination, output)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py REPO NEW_OUTPUT R135_DATA")
    main(*(Path(value).resolve() for value in sys.argv[1:]))
