"""Агрегаты точного денежного баланса на общей поддержке"""

from collections import Counter
import csv
from fractions import Fraction
from itertools import combinations
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r138.results.sol_3.api import BUY, FEE, SELL, SHIFT, V, ZERO, _settlement


VARIANTS = ("naive", "safe")
AMOUNTS = ("opening", "paid", "free", "pending", "stock", "nav", "expense", "forced_pending")
MEASURES = (*AMOUNTS, "linked_pending", "cash_at_settlement", "gross_buy", "gross_sale",
            "turnover", "original_opening", "fee", "shift", "voluntary_sale")
DELTAS = ("free", "stock", "expense")


def observe(u):
    naive, safe = (_settlement(u, mode) for mode in VARIANTS)
    if (naive is None) != (safe is None):
        raise ValueError("COMMON_SUPPORT")
    if safe is not None:
        for case in (naive, safe):
            z = case.balance
            buy, sale = case.gross_buy, case.gross_sale
            fee = FEE * ((1 + SHIFT) * buy + (1 - SHIFT) * sale)
            shift = SHIFT * (buy + sale)
            nav = V - fee - shift
            free_check = nav - z["stock"] - (1 - SELL) * sale
            if (nav != z["nav"] or free_check != z["free"]
                    or (free_check >= 0) != z["funded"]):
                raise ValueError("CASH_IDENTITY")
    return bool(u["ready"]), naive, safe


def _counts(ready, cases, total, kind):
    trade = [(ok, z) for ok, z in zip(ready, cases, strict=True) if z.share_trade]
    return dict(
        variant=kind, signals=total, observed=len(cases), unknown=total - len(cases),
        ready_false_observed=sum(not ok for ok in ready),
        share_trades=len(trade), no_share_trades=len(cases) - len(trade),
        admitted_share_trades=sum(ok for ok, _ in trade),
        funded_share_trades=sum(z.balance["funded"] for _, z in trade),
        passing_share_trades=sum(z.balance["funded"] and z.capped for _, z in trade),
        mandatory_sales=sum(z.forced_pending > 0 for z in cases),
        funded=sum(z.balance["funded"] for z in cases),
        exact_zero=sum(z.balance["free"] == 0 for z in cases),
        deficit=sum(not z.balance["funded"] for z in cases),
        limit_failure=sum(not z.capped for z in cases),
        passing=sum(z.balance["funded"] and z.capped for z in cases),
    )


def _projection(z):
    cash = {k: v for k, v in z.balance.items() if k != "funded"}
    buy, sale = z.gross_buy, z.gross_sale
    return dict(
        cash, expense=V - cash["nav"], forced_pending=z.forced_pending,
        linked_pending=cash["pending"] - z.forced_pending,
        cash_at_settlement=cash["free"] + cash["pending"],
        gross_buy=buy, gross_sale=sale, turnover=buy + sale,
        original_opening=cash["opening"] - z.rounding_release,
        fee=FEE * ((1 + SHIFT) * buy + (1 - SHIFT) * sale),
        shift=SHIFT * (buy + sale),
        voluntary_sale=sale - z.forced_pending / (1 - SELL),
    )


def _difference(left, right):
    return [a - b for a, b in zip(left, right, strict=True)]


def _rare(values):
    """Малая поддержка относительно нуля или любого постоянного уровня"""
    frequencies = Counter(values)
    n = len(values)
    count = n - frequencies[0]
    off_constant = n - max(frequencies.values(), default=0)
    return 0 < count < 5 or 0 < off_constant < 5


def _usd_mean(values):
    frequencies = Counter(values)
    n = len(values)
    if n - frequencies[0] < 5 or n - max(frequencies.values(), default=0) < 5:
        return None
    cents = round(sum(values, ZERO) * 100 / n)
    sign = "-" if cents < 0 else ""
    dollar, cent = divmod(abs(cents), 100)
    return f"{sign}{dollar}.{cent:02d}"


def _block_safe(vectors):
    columns = list(vectors.values())
    return not any(_rare(v) for v in columns) and not any(
        _rare(_difference(a, b)) for a, b in combinations(columns, 2)
    )


def window(rows, show_amounts):
    common = [(ready, naive, safe) for ready, naive, safe in rows if naive is not None]
    flags = [ready for ready, _, _ in common]
    cases = {"naive": [a for _, a, _ in common], "safe": [b for _, _, b in common]}
    coverage = dict(
        dates=len(rows), observed=len(common), unknown=len(rows) - len(common),
        ready_false=sum(not ready for ready, _, _ in rows),
        unknown_ready=sum(ready and naive is None for ready, naive, _ in rows),
    )
    by_variant = [_counts(flags, cases[v], len(rows), v) for v in VARIANTS]
    projections = {variant: [_projection(z) for z in cases[variant]] for variant in VARIANTS}
    columns = {variant: {k: [r[k] for r in p] for k in MEASURES}
               for variant, p in projections.items()}
    differences = {k: _difference(columns["safe"][k], columns["naive"][k]) for k in MEASURES}
    comparisons = [dict(metric=k, dates=len(common),
                        positive=sum(x > 0 for x in differences[k]),
                        zero=sum(x == 0 for x in differences[k]),
                        negative=sum(x < 0 for x in differences[k])) for k in DELTAS]
    released = [z.rounding_release for z in cases["safe"]]
    result = dict(coverage=coverage, balance=by_variant, comparison=comparisons,
                  rounding_release=dict(positive=sum(v > 0 for v in released),
                                        zero=sum(v == 0 for v in released)))
    if show_amounts:
        safe_ok = _block_safe(columns["safe"])
        naive_ok = _block_safe(columns["naive"]) and (not safe_ok or _block_safe(differences))
        for row, approved in zip(by_variant, (naive_ok, safe_ok), strict=True):
            for field in AMOUNTS:
                row[f"mean_{field}_usd"] = (
                    _usd_mean(columns[row["variant"]][field]) if approved else None
                )
        for row in comparisons:
            row["mean_safe_minus_naive_usd"] = (
                _usd_mean(differences[row["metric"]]) if naive_ok and safe_ok else None
            )
        result["rounding_release"]["mean_usd"] = _usd_mean(released)
    return result


def summarize(rows, strict_end, scope):
    splits = {"strict": [], "later": []}
    dates = set()
    for u in rows:
        day = u["day"]
        if day in dates:
            raise ValueError("DUPLICATE_SIGNAL")
        dates.add(day)
        strict = u["end"] <= strict_end
        scope["signals"] += 1
        scope["ready"] += int(bool(u["ready"]))
        scope["strict_signals"] += int(strict)
        scope["strict_ready"] += int(strict and bool(u["ready"]))
        splits["strict" if strict else "later"].append(observe(u))
    early = window(splits["strict"], True)
    late = window(splits["later"], False)
    safe, safe_late = early["balance"][1], late["balance"][1]
    if any(r["deficit"] or r["limit_failure"] for r in (safe, safe_late)):
        status, reason = "STOP", "SAFE_CONSTRAINT"
    elif safe["admitted_share_trades"] == 0:
        status, reason = "UNKNOWN", "NO_OBSERVED_ADMITTED_SHARE_TRADE"
    else:
        status, reason = "OK", None
    return dict(status=status, reason=reason, actual_settlement="UNKNOWN", scope=scope,
                strict=early, later=late)


def number(value):
    if value is None:
        return "-"
    sign = "-" if value.startswith("-") else ""
    integer, fraction = value.lstrip("-").split(".")
    return sign + f"{int(integer):,}".replace(",", " ") + "," + fraction


def section(result):
    strict = result["strict"]
    cover = strict["coverage"]
    naive, safe = strict["balance"]
    later = result["later"]["coverage"]
    pair = {row["metric"]: row for row in strict["comparison"]}
    n = cover["observed"]
    lines = [
        "# Касса целых пакетов при задержке выручки",
        "",
        f"Из {cover['dates']} строгих срезов цены позволили собрать оба пакета на {n}, "
        f"на {cover['unknown']} срезах ответ UNKNOWN. У safe кассы хватало на {safe['funded']} из {n} "
        f"пакетов, у naive - на {naive['funded']}. Кассу и оба лимита выдержали {safe['passing']} "
        f"пакетов safe и {naive['passing']} naive. Сделки в целых акциях при допущенном составе "
        f"есть на {safe['admitted_share_trades']} срезах safe и {naive['admitted_share_trades']} naive. "
        f"Наблюдаемых срезов с общим отказом состава {safe['ready_false_observed']}. "
        f"На позднем участке наблюдаемы {later['observed']} из {later['dates']} срезов",
        "",
        "| Вариант | Исходная касса | Покупки с расходами | Доступный остаток | Чистое требование | Из него обязательный выход | Акции | Итоговая стоимость | Расходы |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in strict["balance"]:
        fields = ("opening", "paid", "free", "pending", "forced_pending", "stock", "nav", "expense")
        values = " | ".join(number(row[f"mean_{f}_usd"]) for f in fields)
        lines.append(f"| {row['variant']} | {values} |")
    lines += [
        "",
        f"Средние в USD на один условный счет 100 000 USD, общая поддержка {n} срезов до проверки "
        "лимитов. Разности рассчитаны до округления средних. Прочерк означает подавленную численную оценку. "
        f"Округление входа высвободило в среднем {number(strict['rounding_release']['mean_usd'])} USD, "
        f"положительный остаток от дробных частей есть на {strict['rounding_release']['positive']} срезах. "
        f"Число срезов, где safe повысил доступный остаток относительно naive, равно "
        f"{pair['free']['positive']}, число снижений - {pair['free']['negative']}. Средняя разность составила "
        f"{number(pair['free']['mean_safe_minus_naive_usd'])} USD, разность стоимости акций "
        f"{number(pair['stock']['mean_safe_minus_naive_usd'])} USD",
        "",
        "У safe исходные количества уже целые к моменту пересчета цели. Формула simple ограничивает "
        "расход покупки исходной кассой. При округлении вниз только цели покупка в каждой бумаге "
        "может уменьшиться или остаться прежней. Поэтому точный остаток неотрицателен. "
        "Продажи могут вырасти в пределах стоимости всех входящих акций вместе с обязательным "
        "выходом. Верхняя оценка затрат simple сохраняется, а целевые позиции после округления уменьшаются. "
        "Чистая выручка от целых продаж и обязательного выхода учитывается в итоговой стоимости "
        "как отдельное требование к расчету",
        "",
        "Учебный пример со счетом 100 000 USD и ценой 10 USD за акцию. Исходные 20 акций и касса "
        "10,02001 USD позволяют оплатить еще одну акцию с расходами ровно до нуля. "
        "Теперь пусть до округления прежняя позиция по отметке стоит 200,01 USD, цель остается 210 USD, "
        "а исходная касса до округления ровно покрывает разницу 9,99 USD с расходами. "
        "После округления исходная касса получает еще 0,01 USD. Для naive покупка становится "
        "целой акцией, поэтому не хватает 0,00002001 USD. У safe пересчет дает цель меньше 21 акции "
        "и оставляет прежние 20. Денежная проверка в обоих случаях использует точный знак",
        "",
    ]
    if result["status"] != "OK":
        lines.append(f"Статус вывода {result['status']}. Причина {result['reason']}")
    elif naive["deficit"] == 0 and safe["deficit"] == 0:
        lines.append(
            "На наблюдаемой поддержке строгого окна оба варианта покрывали покупки исходной кассой. "
            "Гарантия safe следует из построения. Учебный край показывает возможность дефицита у naive"
        )
    else:
        lines.append(
            "Дефицит у naive показывает, зачем пересчитывать покупки после округления входа "
            "и проверять кассу до поступления продаж"
        )
    lines += [
        "",
        "Номинальная цена подключена после выбора долей. Это отдельные условные пакеты. "
        "Реальные котировки исполнения, сроки расчетов и расходуемость денег UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8",
    )
    for table in ("balance", "comparison"):
        rows = [dict(window=key, **row) for key in ("strict", "later") for row in result[key][table]]
        with (out / f"{table}.csv").open("w", newline="", encoding="utf-8") as file:
            csv_writer = csv.DictWriter(file, fieldnames=tuple(rows[0]))
            csv_writer.writeheader()
            csv_writer.writerows(rows)
    (out / "section.md").write_text(section(result), encoding="utf-8")


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r138 import feed
    from threadpoolctl import threadpool_limits

    scope = dict.fromkeys(("signals", "ready", "strict_signals", "strict_ready"), 0)
    out.mkdir()
    with threadpool_limits(limits=1):
        try:
            if (feed.V != V or Fraction(str(feed.FEE)) != FEE or Fraction(str(feed.SHIFT)) != SHIFT
                    or (1 + FEE) * (1 + SHIFT) - 1 != BUY or 1 - (1 - FEE) * (1 - SHIFT) != SELL):
                raise ValueError("FEED_CONTRACT")
            result = summarize(feed.nominal(data), feed.STRICT_END, scope)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            reason = str(error) if str(error) in {
                "INPUT_STOCK", "SIMPLE_RESERVE", "TARGET_STOCK", "COMMON_SUPPORT",
                "CASH_IDENTITY", "DUPLICATE_SIGNAL", "FEED_CONTRACT",
            } else type(error).__name__
            stop = dict(status="STOP", reason=reason, scope_status="PREFIX_ONLY", scope=scope,
                        actual_settlement="UNKNOWN")
            (out / "summary.json").write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
            (out / "section.md").write_text(
                "# STOP\n\nРасчет остановлен на проверке входа или баланса. Результат UNKNOWN\n",
                encoding="utf-8",
            )
            raise
    write(out, result)


if __name__ == "__main__":
    main()
