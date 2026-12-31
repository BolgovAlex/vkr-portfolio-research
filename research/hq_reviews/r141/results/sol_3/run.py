"""Средние лог-разности и счетчики по общей строгой панели"""

import csv
from itertools import combinations
import json
from math import fsum, isclose, log1p, ulp
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r141.results.sol_3.api import Effect, YEAR, _average, _costs_from_windows, _months, _windows


MAIN = ("B", "H")
FIELDS = ("net", "gross", "drag")
MIN_SUPPORT = 5


def _sign(x):
    return int(x > 0) - int(x < 0)


def _sign_counts(windows):
    before = tuple(_sign(r.gross) for r in windows)
    after = tuple(_sign(r.net) for r in windows)
    switches = sum(a != b for a, b in zip(before, after, strict=True))
    reversals = sum(a * b < 0 for a, b in zip(before, after, strict=True))
    return dict(
        windows=len(windows), net_positive=after.count(1), net_zero=after.count(0),
        net_negative=after.count(-1), gross_positive=before.count(1), gross_zero=before.count(0),
        gross_negative=before.count(-1), sign_changes=switches,
        strict_reversals=reversals, changes_via_zero=switches - reversals,
    )


def _axis_vectors(months, windows, weights):
    month_weights = tuple(
        fsum(weights[max(0, i - YEAR + 1) : i + 1]) for i in range(len(months))
    )
    return {
        field: (
            tuple(w * getattr(row, field) for w, row in zip(weights, windows, strict=True)),
            tuple(w * getattr(row, field) for w, row in zip(month_weights, months, strict=True)),
        ) for field in FIELDS
    }


def _difference_support(new, *old):
    # В проверке раскрытия не опираемся на остаток двоичного вычитания
    return sum(
        abs(fsum(terms)) > 8 * fsum(ulp(x) for x in terms)
        for terms in zip(new, *old, strict=True)
    )


def _rare(n):
    return 0 < n < MIN_SUPPORT


def _publishable(columns, published):
    vectors = list(columns.values())
    if any(sum(x != 0.0 for x in axis) < MIN_SUPPORT for pair in vectors for axis in pair):
        return False

    pairs = list(combinations(vectors, 2))
    pairs.extend((a, b) for a in vectors for row in published for b in row.values())
    if any(_rare(_difference_support(a, tuple(-x for x in b)))
           for left, right in pairs for a, b in zip(left, right, strict=True)):
        return False

    # Защитить естественные разности трех опубликованных пар
    for first, second in combinations(published, 2):
        for key in FIELDS:
            for a, b, c in zip(columns[key], first[key], second[key], strict=True):
                minus_b = tuple(-x for x in b)
                minus_c = tuple(-x for x in c)
                if (_rare(_difference_support(a, minus_b, minus_c))
                        or _rare(_difference_support(a, minus_b, c))
                        or _rare(_difference_support(a, b, minus_c))):
                    return False
    return True


def _decomposition(pair, sample, months, windows, weights, published):
    keep = tuple(row for row, w in zip(windows, weights, strict=True) if w > 0)
    row = dict(candidate=pair[0], control=pair[1], sample=sample, **_sign_counts(keep))
    columns = _axis_vectors(months, windows, weights)
    row.update({f"{key}_month_support": sum(v != 0.0 for v in columns[key][1]) for key in FIELDS})
    values = _costs_from_windows(windows, weights)
    approved = _publishable(columns, published)
    if approved:
        published.append(columns)
    row["status"] = "OK" if approved else "SUPPRESSED"
    for key in FIELDS:
        row[f"mean_{key}_log_bp"] = round(10_000 * values[key], 2) if approved else None
    return row


def _subgroup(pair, label, rows, exit_components):
    answer = dict(candidate=pair[0], control=pair[1], cash_month=label, **_sign_counts(rows))
    answer["mean_net_sign"] = _sign(fsum(r.net for r in rows)) if rows else None
    answer["mean_gross_sign"] = _sign(fsum(r.gross for r in rows)) if rows else None
    answer["mean_drag_sign"] = _sign(fsum(r.drag for r in rows)) if rows else None
    answer["cash_month_drag_sign"] = _sign(fsum(exit_components)) if rows else None
    answer["cash_month_drag_nonzero"] = sum(x != 0.0 for x in exit_components)
    return answer


def _cash_windows(pair, ready, months, windows):
    output = []
    for no_choice in (True, False):
        indexes = [i for i in range(len(windows)) if (not all(ready[i : i + YEAR])) == no_choice]
        group = [windows[i] for i in indexes]
        exit_drag = [fsum(months[j].drag for j in range(i, i + YEAR) if not ready[j])
                     for i in indexes]
        output.append(_subgroup(pair, "with" if no_choice else "without", group, exit_drag))
    return output


def _exit_months(pair, b, c, ready, months):
    positions = [i for i, ok in enumerate(ready) if not ok]
    gross_changed = sum(months[i].gross != 0.0 for i in positions)
    return dict(
        candidate=pair[0], control=pair[1], months_without_choice=len(positions),
        candidate_fee_positive=sum(b["fee"][i] > 0 for i in positions),
        control_fee_positive=sum(c["fee"][i] > 0 for i in positions),
        either_fee_positive=sum(b["fee"][i] > 0 or c["fee"][i] > 0 for i in positions),
        gross_difference_nonzero=gross_changed,
        cash_month_drag_sign=_sign(fsum(months[i].drag for i in positions)),
    )


def summarize(p, pairs, tail):
    scope = p["scope"]
    ready = p["ready"]
    if len(ready) != scope["months"] or sum(ready) != scope["ready"] or scope["windows"] != len(ready) - YEAR + 1:
        raise ValueError("PANEL_SCOPE")
    paid_exit = []
    summaries, groups, published = [], [], []
    ordered = (MAIN, *(pair for pair in pairs if pair != MAIN))
    for pair in ordered:
        b, c = (p["books"][key] for key in pair)
        months = _months(b, c)
        windows = _windows(months)
        if len(months) != len(ready) or len(b["loss"]) != len(windows) or len(c["loss"]) != len(windows):
            raise ValueError("PANEL_LENGTH")
        full = (1.0 / len(windows),) * len(windows)
        _, tail_weights = tail(c["loss"])
        for sample, weights in (("all", full), ("control_tail", tail_weights)):
            if pair == MAIN:
                from_losses = fsum((log1p(-x) - log1p(-y)) * w
                                   for x, y, w in zip(b["loss"], c["loss"], weights, strict=True))
                net = _costs_from_windows(windows, weights)["net"]
                if not isclose(net, from_losses, abs_tol=1e-12, rel_tol=1e-12):
                    raise ValueError("NET_CHECK")
            summaries.append(_decomposition(pair, sample, months, windows, weights, published))

        groups.extend(_cash_windows(pair, ready, months, windows))
        paid_exit.append(_exit_months(pair, b, c, ready, months))

    return dict(status="OK", scope=scope, decomposition=summaries, cash_windows=groups,
                cash_months=paid_exit, independent_risk="UNKNOWN")


def _number(value):
    return "-" if value is None else f"{value:.2f}".replace(".", ",")


def _direction(sign):
    return {1: "выше", 0: "равен", -1: "ниже"}.get(sign, "UNKNOWN")


def section(result):
    scope = result["scope"]
    rows = result["decomposition"]
    full = next(r for r in rows if (r["candidate"], r["control"], r["sample"]) == (*MAIN, "all"))
    tail = next(r for r in rows if (r["candidate"], r["control"], r["sample"]) == (*MAIN, "control_tail"))
    groups = {r["cash_month"]: r for r in result["cash_windows"] if (r["candidate"], r["control"]) == MAIN}
    exits = next(r for r in result["cash_months"] if (r["candidate"], r["control"]) == MAIN)
    net, gross, drag = (full[f"mean_{key}_log_bp"] for key in FIELDS)
    attribution = ""
    if net is not None and net < 0 and gross < 0 and drag > 0:
        share = _number(100 * drag / abs(net))
        attribution = f" Комиссионная разница составляет около {share}% величины чистого отставания."
    lines = [
        "# Прямые комиссии и разность годового лог-роста",
        "",
        f"На {scope['windows']} перекрывающихся двенадцатимесячных окнах разность чистого "
        f"лог-роста B и H составила в среднем {_number(full['mean_net_log_bp'])} логарифмического б.п. "
        f"До прямой комиссии разность равна {_number(full['mean_gross_log_bp'])}, "
        f"вклад дополнительных лог-издержек B равен {_number(full['mean_drag_log_bp'])} логарифмического б.п."
        f"{attribution} "
        f"В хвосте худших 5% потерь H по общим весам чистая разность равна "
        f"{_number(tail['mean_net_log_bp'])}, разность издержек {_number(tail['mean_drag_log_bp'])} логарифмического б.п.",
        "",
        "| Пара | Окна | Окон с весом | После комиссии | До комиссии | Разность лог-издержек | Строгих смен знака |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in rows:
        pair = f"{row['candidate']} минус {row['control']}"
        name = "все" if row["sample"] == "all" else "хвост контроля"
        lines.append(
            f"| {pair} | {name} | {row['windows']} | "
            f"{_number(row['mean_net_log_bp'])} | {_number(row['mean_gross_log_bp'])} | "
            f"{_number(row['mean_drag_log_bp'])} | {row['strict_reversals']} |"
        )
    lines += [
        "",
        "Все средние в 10 000 × натуральная лог-разность. Ненулевая масса крайнего окна "
        "хвоста включена по общим весам контроля для обеих сторон. Прочерк означает "
        "подавление оценки по поддержке. В столбцах со знаками учитывается число окон "
        "с положительным весом, средние по хвосту учитывают сами веса. "
        f"На всех окнах B минус H знак до и после прямой комиссии различался в "
        f"{full['sign_changes']} из {full['windows']} случаев, в том числе "
        f"строгих разворотов {full['strict_reversals']}, переходов через ноль {full['changes_via_zero']}",
        "",
        "Множитель до комиссии равен G + f, где G - сохраненный чистый множитель, f - комиссия "
        "в долях входящего счета. Логарифмическая разность начисленных расходов за месяц "
        "равна разности log1p(f / G) двух счетов. Сумма за 12 месяцев вычитается из лог-разности "
        "до комиссии. С учетом этих расходов денежная потеря за окно определяется "
        "произведением чистых множителей и измеряется в процентных пунктах. "
        "Декомпозиция относится к лог-разности",
        "",
        "Условный пример выхода в деньги. Комиссия с оборота 80% входящего счета при тарифе 3 б.п. "
        "равна 0,024% капитала. Если до комиссии множитель равен 1, чистый множитель равен 0,99976. "
        "В этом месяце весь отрицательный лог-рост около 2,4003 логарифмического б.п. "
        "приходится на прямую комиссию",
        "",
        f"С хотя бы одним месяцем без разрешенного выбора средний чистый лог-рост B "
        f"{_direction(groups['with']['mean_net_sign'])} H на группе из {groups['with']['windows']} окон. "
        f"На {groups['without']['windows']} окнах с допуском в каждом месяце он "
        f"{_direction(groups['without']['mean_net_sign'])} H. В {exits['months_without_choice']} месяцах "
        f"без допуска комиссия у B была положительна в {exits['candidate_fee_positive']}, "
        f"у H - в {exits['control_fee_positive']}. Число месяцев без допуска с ненулевой "
        f"разностью до комиссии равно {exits['gross_difference_nonzero']}. "
        f"Лог-издержки этих месяцев дают ненулевой вклад в разность на "
        f"{groups['with']['cash_month_drag_nonzero']} окнах. Эти комиссии относятся к прежним "
        "позициям при переходе в деньги",
        "",
        "Вычисление использует прежние позиции и оборот при тарифе 3 б.п. на сторону. "
        "Вклад до прямой комиссии включает все различия составов и состояний счетов. "
        "Годовые окна перекрываются. Самостоятельный эффект модели, независимый годовой риск "
        "и фактическое исполнение остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8",
    )
    for table in ("decomposition", "cash_windows", "cash_months"):
        rows = result[table]
        with (out / f"{table}.csv").open("w", newline="", encoding="utf-8") as file:
            csv_writer = csv.DictWriter(file, fieldnames=tuple(rows[0]))
            csv_writer.writeheader()
            csv_writer.writerows(rows)
    (out / "section.md").write_text(section(result), encoding="utf-8")


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r141 import feed
    from threadpoolctl import threadpool_limits

    out.mkdir()
    scope = {}
    with threadpool_limits(limits=1):
        try:
            p = feed.panel(data)
            scope = p["scope"]
            result = summarize(p, feed.PAIRS, feed.tail)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            reason = str(error) if str(error) in {
                "PANEL_SCOPE", "PANEL_LENGTH", "NET_CHECK", "LOG_IDENTITY", "MONTH_INPUT",
                "GROSS_MULTIPLIER", "WINDOW_LENGTH", "WINDOW_WEIGHTS",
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
