"""Авторская сверка и закрытие малых вкладов R142"""

from dataclasses import dataclass
import csv
from itertools import combinations
import json
from math import fsum, isclose, prod, ulp
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r142.results.sol_3.api import YEAR, _account


CHECK = 1e-10
FEE_FIELDS = ("candidate", "control", "difference")


@dataclass(frozen=True)
class Measure:
    monthly: tuple
    annual: tuple = ()


def sign(x):
    return int(x > 0) - int(x < 0)


def pp(x):
    return round(100.0 * x, 4)


def support(values):
    return sum(v != 0.0 for v in values)


def _small(n):
    return 0 < n < 5


def _difference_support(a, b):
    # При защите малых групп не считаем остатки двоичного вычитания вкладом
    return sum(abs(x - y) > 8 * fsum((ulp(x), ulp(y))) for x, y in zip(a, b, strict=True))


def _rare_difference(a, b):
    return _small(_difference_support(a.monthly, b.monthly)) or (
        bool(a.annual and b.annual) and _small(_difference_support(a.annual, b.annual))
    )


def publishable(measures, released):
    if any(support(m.monthly) < 5 or (m.annual and support(m.annual) < 5) for m in measures):
        return False
    return not any(_rare_difference(a, b) for a, b in combinations(measures, 2)) and not any(
        _rare_difference(a, b) for a in measures for b in released
    )


def _difference(left, right):
    return tuple(a - b for a, b in zip(left, right, strict=True))


def _fee_output(terms, amounts, released):
    measures = [Measure(terms[key]) for key in FEE_FIELDS]
    ok = publishable(measures, released)
    row = dict(status="OK" if ok else "SUPPRESSED")
    for key in FEE_FIELDS:
        row[f"{key}_months"] = support(terms[key])
        row[f"{key}_sign"] = sign(amounts[key])
        row[f"{key}_pp"] = pp(amounts[key]) if ok else None
    if ok:
        released.extend(measures)
    return row


def _verify(case, result, refund, gap_months, gap_windows):
    if (abs(fsum(gap_months) - refund.gap) > CHECK
            or abs(fsum(gap_windows) - refund.gap) > CHECK
            or abs(fsum(refund.months) - result["refund_bound"]) > CHECK
            or abs(fsum(k * (m["fx"] - m["fy"])
                        for k, m in zip(case["k"], case["months"], strict=True)) - result["difference"]) > CHECK):
        raise ValueError("ES_IDENTITY")

    side = refund.side
    net = tuple(m["g" + side] for m in case["months"])
    gross = tuple(m["g" + side] + m["f" + side] for m in case["months"])
    for i, (w, weighted) in enumerate(zip(case["w" + side], refund.windows, strict=True)):
        direct = w * (prod(gross[i : i + YEAR]) - prod(net[i : i + YEAR]))
        if not isclose(weighted, direct, rel_tol=0.0, abs_tol=CHECK):
            raise ValueError("REFUND_CHECK")


def evaluate(pair, case, released):
    result, x, y, refund = _account(case)
    diff = _difference(x, y)
    gap_months = tuple(k * (m["gy"] - m["gx"]) for k, m in zip(case["k"], case["months"], strict=True))
    gap_windows = tuple(w * (l - r) for w, l, r in zip(case["w"], case["x"], case["y"], strict=True))
    _verify(case, result, refund, gap_months, gap_windows)

    gap_measure = Measure(gap_months, gap_windows)
    multiplier = -1 if refund.gap < 0.0 else 1
    abs_gap_measure = Measure(tuple(multiplier * v for v in gap_months),
                              tuple(multiplier * v for v in gap_windows))
    bound_measure = Measure(refund.months, refund.windows)
    gap_ok = publishable([gap_measure], released)
    if gap_ok:
        released.append(gap_measure)
    bound_ok = publishable([bound_measure], released) and not _rare_difference(abs_gap_measure, bound_measure)
    if bound_ok:
        released.append(bound_measure)
    fees = _fee_output(dict(candidate=x, control=y, difference=diff), result, released)
    margin = abs(refund.gap) - result["refund_bound"]
    if refund.gap == 0.0:
        conclusion = "EQUAL_ES"
    elif margin > CHECK:
        conclusion = "INSUFFICIENT"
    else:
        conclusion = "UNKNOWN"
    row = dict(
        pair=pair, windows=len(case["x"]), months=len(case["months"]),
        higher_es_account=pair.split("-")[0 if refund.side == "x" else 1],
        gap_sign=sign(refund.gap), gap_pp=pp(refund.gap) if gap_ok else None,
        gap_publication="OK" if gap_ok else "SUPPRESSED",
        refund_windows=support(refund.windows), refund_months=support(refund.months),
        refund_bound_pp=pp(result["refund_bound"]) if bound_ok else None,
        refund_publication="OK" if bound_ok else "SUPPRESSED",
        gap_minus_bound_sign=sign(margin), refund_result=conclusion,
        **fees,
    )

    cash = tuple(not m["r"] for m in case["months"])
    exits = {key: tuple(value if no_selection else 0.0 for value, no_selection in zip(seq, cash, strict=True))
             for key, seq in (("candidate", x), ("control", y), ("difference", diff))}
    total = {"candidate": x, "control": y, "difference": diff}
    additions = {key: fsum(values) for key, values in exits.items()}
    # Среднее вне выхода не публикуется. Разность двух открытых сумм тоже должна быть безопасна
    complement_ok = not any(_small(support(_difference(total[k], exits[k]))) for k in FEE_FIELDS)
    if not complement_ok:
        exit_fields = dict(status="SUPPRESSED")
        for key in FEE_FIELDS:
            exit_fields.update({f"{key}_months": support(exits[key]), f"{key}_sign": sign(additions[key]),
                                f"{key}_pp": None})
    else:
        exit_fields = _fee_output(exits, additions, released)
    return row, dict(pair=pair, months_without_choice=sum(cash), **exit_fields)


def summarize(p):
    scope = p["scope"]
    summaries, exits, released = [], [], []
    for pair, case in p["cases"].items():
        if len(case["x"]) != scope["windows"] or len(case["months"]) != scope["months"]:
            raise ValueError("PANEL_SCOPE")
        row, exit_row = evaluate(pair, case, released)
        summaries.append(row)
        exits.append(exit_row)
    return dict(status="OK", scope=scope, charges=summaries, exit_charges=exits,
                independent_risk="UNKNOWN")


def number(value):
    return "-" if value is None else f"{value:.4f}".replace(".", ",")


def section(result):
    main = next(r for r in result["charges"] if r["pair"] == "B-H")
    exit_row = next(r for r in result["exit_charges"] if r["pair"] == "B-H")
    scope = result["scope"]
    conclusion = {
        "INSUFFICIENT": "Разрыв сохраняется",
        "UNKNOWN": "Достаточность UNKNOWN",
        "EQUAL_ES": "Исходный разрыв нулевой",
    }
    exit_direction = {
        1: "увеличивает разность ES", -1: "уменьшает разность ES", 0: "имеет нулевую разность вкладов",
    }[exit_row["difference_sign"]]
    lines = [
        "# Сколько прямые комиссии добавляют к разности ES",
        "",
        f"На {scope['windows']} перекрывающихся годовых окнах ES95 B минус H составил "
        f"{number(main['gap_pp'])} п.п. По интегральным весам разложения прямые комиссии "
        f"дали {number(main['difference_pp'])} п.п. этой разности. Предел снижения ES "
        f"счета {main['higher_es_account']} при возврате его списаний равен "
        f"{number(main['refund_bound_pp'])} п.п. "
        f"{conclusion[main['refund_result']]}",
        "",
        "| Пара | Разность ES, п.п. | Комиссии кандидата, п.п. | Комиссии контроля, п.п. | Разность комиссий, п.п. | Счет с большим ES | Предел возврата, п.п. | Вывод о возврате |",
        "| --- | ---: | ---: | ---: | ---: | --- | ---: | --- |",
    ]
    for row in result["charges"]:
        labels = ("gap_pp", "candidate_pp", "control_pp", "difference_pp")
        values = " | ".join(number(row[k]) for k in labels)
        lines.append(f"| {row['pair']} | {values} | {row['higher_es_account']} | "
                     f"{number(row['refund_bound_pp'])} | {conclusion[row['refund_result']]} |")
    lines += [
        "",
        "В разложении по месяцам умножаем каждое прямое списание на готовый коэффициент k. "
        "Он переносит массу интегральных весов годовых окон на входящие в них месяцы. "
        "Положительная разность двух вкладов увеличивает потерю кандидата относительно контроля. "
        f"Без допуска выбора бумаг было {exit_row['months_without_choice']} месяцев. "
        f"Для B и H число ненулевых взвешенных списаний в этой группе равно "
        f"{exit_row['candidate_months']} и {exit_row['control_months']}, "
        f"число вкладов в их разность равно {exit_row['difference_months']}. "
        f"Для B минус H прямой вклад этих месяцев {exit_direction}. "
        "При малой поддержке денежный вклад выхода остается закрытым",
        "",
        "Внутри одного окна при тех же позициях множитель после возврата списаний не выше "
        "произведения G + f. Разность этого произведения и исходного определяет предел уменьшения "
        "денежной потери в окне. Веса исходного хвоста счета с большим ES дают его исходный ES. "
        "После возврата максимум по допустимым весам как минимум равен среднему новой потери "
        "на этих же окнах с прежними весами. Поэтому ES может снизиться не более чем на "
        "взвешенную сумму оконных возвратов с исходными весами этого счета",
        "",
        "Вымышленный пример. Два окна с потерями 30,00% и 29,99%, у первого допустим полный возврат "
        "0,03 п.п., у второго ноль. Верхняя граница снижения ES равна 0,03 п.п. "
        "После возврата худшим становится второе окно и ES снижается на 0,01 п.п. "
        "Вклад комиссии в разложение разности ES двух счетов использует общие интегральные веса. "
        "Предел возврата использует хвост одного счета и эффект возврата внутри каждого окна",
        "",
        "Это арифметика уже состоявшихся решений при тарифе 3 б.п. на сторону. "
        "Возврат моделируется при тех же позициях, обороте и годовых окнах. "
        "Окна перекрываются. Самостоятельный эффект модели, независимый годовой риск "
        "и результат новой политики остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8",
    )
    for table in ("charges", "exit_charges"):
        rows = result[table]
        with (out / f"{table}.csv").open("w", newline="", encoding="utf-8") as file:
            csv_writer = csv.DictWriter(file, fieldnames=tuple(rows[0]))
            csv_writer.writeheader()
            csv_writer.writerows(rows)
    (out / "section.md").write_text(section(result), encoding="utf-8")


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r142 import feed
    from threadpoolctl import threadpool_limits

    out.mkdir()
    scope = {}
    with threadpool_limits(limits=1):
        try:
            p = feed.panel(data)
            scope = p["scope"]
            result = summarize(p)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            reason = str(error) if str(error) in {
                "PANEL_SCOPE", "ES_IDENTITY", "REFUND_CHECK", "FEE_INPUT", "TAIL_INPUT", "REFUND_INPUT",
            } else type(error).__name__
            stop = dict(status="STOP", reason=reason, scope=scope, independent_risk="UNKNOWN")
            (out / "summary.json").write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
            (out / "section.md").write_text(
                f"# STOP\n\nРазложение остановлено при проверке {reason}. Результат UNKNOWN\n", encoding="utf-8",
            )
            raise SystemExit(1) from None
    write(out, result)


if __name__ == "__main__":
    main()
