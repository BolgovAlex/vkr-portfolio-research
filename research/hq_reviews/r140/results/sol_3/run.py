"""Проверка достижимости и открытые счетчики R140"""

from collections import Counter
import csv
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r140.results.sol_3.api import BUY, MODES, SELL, V, ZERO, funding


KINDS = ("STOP", "EMPTY", "SELL", "BUY", "MIXED")


def observe(t, mode, feed):
    result = funding(t, mode)
    opened = t["amounts"]
    unit = t["unit"]
    limits = feed.bounds(t, mode)
    remaining = feed.greedy(t, mode)
    gross = feed.value(t, opened)
    lower = feed.value(t, remaining)
    upper = min(t["basket"], sum((p * n for p, n in zip(unit, limits, strict=True)), ZERO))
    room = t["basket"] - lower
    zero = (0,) * len(opened)
    one_can_remain = any(
        feed.permit(t, tuple(int(i == j) for j in range(len(opened))), mode)
        for i in range(len(opened))
    )
    immediate = feed.permit(t, opened, mode)
    if (gross <= 0 or result["open_value"] != gross
            or not ZERO <= result["lower"] == lower <= result["upper"] == upper <= gross
            or not feed.permit(t, zero, mode) or not feed.permit(t, remaining, mode)
            or any(n < cap and p <= room for n, cap, p in zip(remaining, limits, unit, strict=True))
            or immediate != (lower == gross) or one_can_remain != (lower > 0)):
        raise ValueError("RESIDUAL_CHECK")

    gross_confirmed = t["state"]["e"] + sum(
        ((q - x) * p for q, x, p in zip(opened, remaining, unit, strict=True)), ZERO,
    )
    if (result["pending_min"] != (1 - SELL) * gross_confirmed
            or result["pending_max"] - result["pending_min"] != (1 - SELL) * lower
            or result["cash"] != t["A"] - t["F"] - result["pending_max"]
            or result["cash"] < 0):
        raise ValueError("CASH_CHECK")
    return dict(result, immediate=immediate, intermediate=one_can_remain and not immediate)


def counters(mode, cases):
    immediate = sum(c["immediate"] for c in cases)
    intermediate = sum(c["intermediate"] for c in cases)
    return dict(
        mode=mode, mixed=len(cases), immediate=immediate, intermediate=intermediate,
        full_confirmation_only=len(cases) - immediate - intermediate,
        positive_lower=sum(c["lower"] > 0 for c in cases),
        certified_value=sum(c["lower"] == c["upper"] for c in cases),
        positive_gap=sum(c["lower"] < c["upper"] for c in cases),
        confirm_positive_value_required=sum(c["upper"] < c["open_value"] for c in cases),
        cash_positive=sum(c["cash"] > 0 for c in cases),
        cash_at_zero=sum(c["cash"] == 0 for c in cases),
        pending_min_positive=sum(c["pending_min"] > 0 for c in cases),
        pending_variable=sum(c["pending_max"] > c["pending_min"] for c in cases),
    )


def _rare(values):
    freq = Counter(values)
    n = len(values)
    return 0 < n - freq[0] < 5 or 0 < n - max(freq.values(), default=0) < 5


def residual_share(cases):
    if not cases:
        return dict(status="UNKNOWN", dates=0, mean_lower_share=None)
    shares = tuple(c["lower"] / c["open_value"] for c in cases)
    mean = sum(shares, ZERO) / len(shares)
    checks = (
        shares,
        tuple(1 - x for x in shares),
        tuple(x - mean for x in shares),
        tuple(c["upper"] / c["open_value"] - x for c, x in zip(cases, shares, strict=True)),
    )
    if sum(x != 0 for x in shares) < 5 or any(_rare(v) for v in checks):
        return dict(status="SUPPRESSED", dates=len(shares), mean_lower_share=None)
    scaled = round(mean * 1_000_000)
    whole, remainder = divmod(scaled, 1_000_000)
    return dict(status="OK", dates=len(shares), mean_lower_share=f"{whole}.{remainder:06d}")


def collect(rows, feed, scope, counts, cases):
    seen = set()
    for t in rows:
        day = t["state"]["day"]
        if day in seen or t["kind"] not in KINDS:
            raise ValueError("SIGNAL")
        seen.add(day)
        strict = t["state"]["end"] <= feed.STRICT_END
        key = "strict" if strict else "later"
        kind = t["kind"]
        scope["signals"] += 1
        scope["strict_signals"] += int(strict)
        counts[key][kind] += 1
        if kind == "MIXED":
            scope["strict_mixed" if strict else "late_mixed"] += 1
            by_mode = {mode: observe(t, mode, feed) for mode in MODES}
            if by_mode["risk"]["upper"] < by_mode["strict"]["upper"]:
                raise ValueError("RISK_UPPER")
            for mode, value in by_mode.items():
                cases[key][mode].append(value)


def window(counts, cases):
    return dict(
        packages={kind: counts[kind] for kind in KINDS},
        funding=[counters(mode, cases[mode]) for mode in MODES],
        risk_lower_higher=sum(r["lower"] > s["lower"]
                              for s, r in zip(cases["strict"], cases["risk"], strict=True)),
        risk_lower_smaller=sum(r["lower"] < s["lower"]
                               for s, r in zip(cases["strict"], cases["risk"], strict=True)),
    )


def percent(share):
    scaled = round(Fraction(share) * 10_000)
    whole, rest = divmod(scaled, 100)
    return f"{whole},{rest:02d}%"


def section(result):
    strict = result["strict"]["funding"][0]
    risk = result["strict"]["funding"][1]
    later = result["later"]["funding"][0]
    scope = result["scope"]
    share = result["strict_residual_share"]
    lines = [
        "# Стоимость неподтвержденного остатка и касса до покупки",
        "",
        f"В строгом окне из {scope['strict_signals']} дат смешанных пакетов было {strict['mixed']}. "
        f"Число допусков strict без подтверждения равно {strict['immediate']}. Частичного подтверждения "
        f"хватило на {strict['intermediate']} датах, полного требовали {strict['full_confirmation_only']}. "
        f"В позднем окне из {later['mixed']} смешанных пакетов промежуточный допуск "
        f"доступен у {later['intermediate']}. Обязательный выход e целиком исполнен по модели "
        "и исключен из признака смешанного пакета",
        "",
        "| Режим на строгих смешанных датах | Сразу | После части продаж | Только после всех продаж | Денежные границы совпали | Положительный разрыв |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in (strict, risk):
        lines.append(
            f"| {row['mode']} | {row['immediate']} | {row['intermediate']} | {row['full_confirmation_only']} | "
            f"{row['certified_value']} | {row['positive_gap']} |"
        )
    lines += [
        "",
        "У каждой продажи сначала ограничиваем количество акций размером строки и потолком стоимости. "
        "Затем стоимость любого остатка ограничена одновременно суммой стоимостей разрешенных акций "
        "и совокупным пределом. Минимум этих двух сумм дает верхнюю денежную границу U. "
        "Жадный набор по наименьшей цене дает достижимую стоимость L, так как ни один набор "
        "такого же числа акций не стоит меньше самых дешевых. Равенство L и U устанавливает денежный "
        "максимум. Положительный разрыв U − L ограничивает возможный недобор жадного набора",
    ]
    if share["mean_lower_share"] is not None:
        lines += [
            "",
            f"Средняя по всем {share['dates']} смешанным строгим датам доля жадного остатка "
            f"к исходным связанным продажам в strict составила {percent(share['mean_lower_share'])}. "
            "Сначала делили внутри даты, затем усредняли доли с одинаковым весом",
        ]
        if strict["certified_value"] == strict["mixed"]:
            lines[-1] += " На каждой из этих дат L = U, поэтому это средняя максимальная доля"
    else:
        lines += [
            "",
            "Для средней денежной доли действует ограничение публикации по поддержке разностей. "
            "В таблице приведены счетчики без денежных средних",
        ]

    lines += [
        "",
        "Условный пример стоимости. При совокупном пределе 9 USD можно оставить две акции "
        "по 4 USD либо одну по 9 USD. Жадный проход оставляет больше акций на 8 USD, "
        "здесь максимальную стоимость 9 USD дает одна акция",
        "",
        "Для жадного остатка L подтвержденная связанная продажа равна O − L, где O - стоимость всей "
        "связанной продажи. Чистое требование начинается с (1 − b)(e + O − L) и при полном "
        "исполнении доходит до (1 − b)(e + O). Оба конца допустимы при данном наборе подтверждений. "
        "До зачисления доступная касса проверяется по нижнему исходному остатку C и полной оплате "
        "покупок (1 + a)B. Учет будущих исполнений продаж меняет требование, а худшая свободная "
        "касса остается равной C − (1 + a)B",
        "",
        f"На строгих смешанных датах касса после всех покупок положительна у {strict['cash_positive']} "
        f"пакетов. Число пакетов с точным нулем равно {strict['cash_at_zero']}. Диапазон требования "
        f"после жадных подтверждений ненулевой на {strict['pending_variable']} датах. "
        f"В диагностическом режиме risk денежные границы расходятся у {risk['positive_gap']} пакетов. "
        "У этих пакетов точный денежный максимум не следует из жадного остатка",
        "",
        "Условный денежный пример. Покупка на 1 000 USD по отметкам требует 1 002,001 USD. "
        "При кассе 1 000 USD даже чистая выручка по исполненным продажам к расчету не закрывает "
        "нехватку до зачисления. При кассе 1 003 USD остаток в основной модели равен 0,999 USD. "
        "Если комиссия с продажи на 2 017 USD списывается отдельно с кассы, на нее понадобится "
        "еще 2,014983 USD, и остаток станет отрицательным. Комиссию при таком порядке учитывают "
        "в кассе, а в требовании оставляют выручку после ценового сдвига",
        "",
        "Вывод относится к фиксированному пакету и условным отметкам. Фактическое подтверждение, "
        "зачисление, расходуемость денег и сокращение времени ожидания остаются UNKNOWN",
    ]
    if result["status"] == "STOP":
        lines.extend(("", f"Статус STOP. Причина {result['reason']}. Счетчики относятся к обработанной части"))
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8",
    )
    tables = {
        "packages": [dict(window=key, **result[key]["packages"]) for key in ("strict", "later")],
        "funding_counts": [dict(window=key, **row)
                           for key in ("strict", "later") for row in result[key]["funding"]],
    }
    for name, rows in tables.items():
        with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            csv_writer = csv.DictWriter(file, fieldnames=tuple(rows[0]))
            csv_writer.writeheader()
            csv_writer.writerows(rows)
    (out / "section.md").write_text(section(result), encoding="utf-8")


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r140 import feed
    from threadpoolctl import threadpool_limits

    scope = dict.fromkeys(("signals", "strict_signals", "strict_mixed", "late_mixed"), 0)
    counts = {key: Counter() for key in ("strict", "later")}
    cases = {key: {mode: [] for mode in MODES} for key in counts}
    status, reason = "OK", None
    out.mkdir()
    with threadpool_limits(limits=1):
        try:
            if (feed.V, feed.previous.BUY, feed.SELL, feed.MODES) != (V, BUY, SELL, MODES):
                raise ValueError("FEED_CONTRACT")
            collect(feed.walk(data), feed, scope, counts, cases)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            status = "STOP"
            reason = str(error) if str(error) in {
                "RESIDUAL_CHECK", "CASH_CHECK", "MIXED_MODE", "RISK_UPPER",
                "RESIDUAL_LIMIT", "SIGNAL", "FEED_CONTRACT",
            } else type(error).__name__

    share = (residual_share(cases["strict"]["strict"]) if status == "OK"
             else dict(status="UNKNOWN", dates=0, mean_lower_share=None))
    result = dict(status=status, reason=reason, actual_settlement="UNKNOWN", scope=scope,
                  strict=window(counts["strict"], cases["strict"]), later=window(counts["later"], cases["later"]),
                  strict_residual_share=share)
    write(out, result)
    if status == "STOP":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
