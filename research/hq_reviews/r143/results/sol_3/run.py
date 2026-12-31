"""Денежный допуск шести фиксированных пакетов"""

from collections import Counter
import csv
from dataclasses import dataclass
from itertools import combinations
import json
from math import fsum
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r143.results.sol_3.api import EPS, cash


SCENARIOS = {"original": (0.0003, 0.0), "stress": (0.001, 0.001)}
CAPITAL = ("initial", "required", "proceeds", "gap")


@dataclass(frozen=True)
class Case:
    ready: bool
    moved: float
    packages: dict
    reference: dict
    same_nominals: bool
    forced_exit: bool


def _gap(z):
    return fsum((z["required"], -z["initial"]))


def observe(row, feed):
    current, exit_weight = row["c"], row["e"]
    gross = {arm: feed.sides(current, exit_weight, row["goals"][arm]) for arm in feed.ARMS}
    base_buy, base_sell = gross["base"]
    same = all(abs(b - base_buy) <= EPS and abs(s - base_sell) <= EPS for b, s in gross.values())
    if not same:
        raise ValueError("NOMINAL_INVARIANCE")

    # Независимая сверка покупки на базовом пакете через оборот и чистую сторону
    target = row["goals"]["base"]
    net_order = fsum((fsum(target), -fsum(current), -exit_weight))
    turnover = fsum((exit_weight, *(abs(a - b) for a, b in zip(current, target, strict=True))))
    buy_check = fsum((turnover, net_order)) / 2.0
    before_check = 1.0 - fsum((*current, exit_weight))
    packages, reference = {}, {}
    for plan, (fee, slip) in SCENARIOS.items():
        buy_factor = (1.0 + fee) * (1.0 + slip)
        sale_factor = (1.0 - fee) * (1.0 - slip)
        packages[plan] = {arm: cash(row, arm, fee, slip) for arm in feed.ARMS}
        reference[plan] = fsum((buy_check * buy_factor, -before_check))
        if abs(reference[plan] - _gap(packages[plan]["base"])) > EPS:
            raise ValueError("CASH_REFERENCE")
        for arm, z in packages[plan].items():
            b, s = gross[arm]
            after = fsum((z["initial"], z["proceeds"], -z["required"]))
            capital = fsum((1.0, -(buy_factor - 1.0) * b, -(1.0 - sale_factor) * s))
            if abs(after - (capital - fsum(row["goals"][arm]))) > EPS:
                raise ValueError("CASH_IDENTITY")
    if not row["ready"] and any(b != 0.0 for b, _ in gross.values()):
        raise ValueError("CASH_EXIT")
    moved = fsum(row["groups"][side]["moved"] for side in ("buy", "sell"))
    return Case(bool(row["ready"]), moved, packages, reference, same, exit_weight > EPS)


def arm_counts(cases, plan, arm):
    packages = [v.packages[plan][arm] for v in cases]
    zeros = sum(z["fraction"] == 0.0 for z in packages)
    unknown = sum(z["fraction"] is None for z in packages)
    return dict(
        scenario=plan, arm=arm, months=len(packages),
        funded_without_proceeds=zeros, needs_proceeds=len(packages) - zeros - unknown,
        impossible_with_all_proceeds=unknown,
        material_shortage_before_proceeds=sum(_gap(z) > EPS for z in packages),
        near_zero_shortage=sum(0.0 < _gap(z) <= EPS for z in packages),
        no_sales_funded=sum(z["proceeds"] == 0.0 and z["fraction"] == 0.0 for z in packages),
        no_sales_impossible=sum(z["proceeds"] == 0.0 and z["fraction"] is None for z in packages),
        above_base_buy_cost=sum(z["required"] - v.packages[plan]["base"]["required"] > EPS
                                for v, z in zip(cases, packages, strict=True)),
        below_base_buy_cost=sum(v.packages[plan]["base"]["required"] - z["required"] > EPS
                                for v, z in zip(cases, packages, strict=True)),
    )


def pair_counts(cases, plan, floor):
    eligible = [v.packages[plan] for v in cases if v.moved > floor]
    counts = dict.fromkeys(("both_without_proceeds", "only_hist_without_proceeds",
                            "only_equal_without_proceeds", "neither_without_proceeds",
                            "both_with_all_proceeds", "material_shortage_either"), 0)
    for r in eligible:
        a, b = r["hist"]["fraction"], r["equal"]["fraction"]
        counts["both_without_proceeds"] += a == 0.0 and b == 0.0
        counts["only_hist_without_proceeds"] += a == 0.0 and b != 0.0
        counts["only_equal_without_proceeds"] += b == 0.0 and a != 0.0
        counts["neither_without_proceeds"] += a != 0.0 and b != 0.0
        counts["both_with_all_proceeds"] += a is not None and b is not None
        counts["material_shortage_either"] += max(_gap(r["hist"]), _gap(r["equal"])) > EPS
    return dict(scenario=plan, transfers="material" if floor else "positive",
                moves=len(eligible), **counts)


def _small(values):
    return 0 < sum(abs(x) > EPS for x in values) < 5


def _difference(a, b):
    return tuple(x - y for x, y in zip(a, b, strict=True))


def _support(values):
    return sum(abs(x) > EPS for x in values)


def _protected(vectors):
    cols = list(vectors.values())
    if any(_small(v) for v in cols):
        return True
    for v in cols:
        most_common = Counter(v).most_common(1)
        if most_common and _small(x - most_common[0][0] for x in v):
            return True
    return any(_small(_difference(a, b)) for a, b in combinations(cols, 2))


def monetary(cases):
    prior_vectors, prior_fractions = None, None
    output = []
    for plan in SCENARIOS:
        d = [v.packages[plan]["base"] for v in cases]
        vectors = {key: tuple(z[key] for z in d) for key in ("initial", "required", "proceeds")}
        vectors["gap"] = tuple(max(0.0, _gap(z)) for z in d)
        vectors["after_full"] = tuple(fsum((z["initial"], z["proceeds"], -z["required"])) for z in d)
        vectors["raw_gap"] = tuple(_gap(z) for z in d)
        differences = ({k: _difference(v, prior_vectors[k]) for k, v in vectors.items()}
                       if prior_vectors is not None else {})
        safe = not _protected(vectors) and not _protected(differences)
        row = dict(scenario=plan, reference_arm="base", months=len(d))
        for key in CAPITAL:
            v = vectors[key]
            row[f"mean_{key}_capital_bp"] = round(10_000 * fsum(v) / len(v), 4) if safe and _support(v) >= 5 else None
        fractions = tuple(z["fraction"] for z in d)
        row["fraction_known"] = sum(x is not None for x in fractions)
        stable = all(x is not None for x in fractions) and _support(fractions) >= 5
        if stable and prior_fractions is not None:
            stable = not _small(_difference(fractions, prior_fractions))
        row["mean_fraction_pct"] = round(100 * fsum(fractions) / len(fractions), 4) if stable else None
        row["fraction_status"] = ("UNKNOWN" if row["fraction_known"] != len(d)
                                  else "OK" if stable else "SUPPRESSED")
        if safe:
            prior_vectors = vectors
        if stable:
            prior_fractions = fractions
        output.append(row)
    return output


def summarize(rows, feed, scope):
    dates, cases = set(), []
    for row in rows:
        day = row["day"]
        if day in dates:
            raise ValueError("DUPLICATE_SIGNAL")
        dates.add(day)
        a = observe(row, feed)
        scope["months"] += 1
        scope["ready"] += int(a.ready)
        scope["matched"] += int(a.moved > 0.0)
        scope["material"] += int(a.moved > EPS)
        cases.append(a)
    for plan in SCENARIOS:
        counted = sum(_gap(a.packages[plan]["base"]) > EPS for a in cases)
        reference = sum(a.reference[plan] > EPS for a in cases)
        if counted != reference:
            raise ValueError("BASE_SHORTAGE_COUNT")
    return dict(
        status="OK", actual_settlement="UNKNOWN", scope=scope,
        arm_counts=[arm_counts(cases, plan, arm) for plan in SCENARIOS for arm in feed.ARMS],
        pair_counts=[pair_counts(cases, plan, floor) for plan in SCENARIOS for floor in (0.0, EPS)],
        monetary=monetary(cases),
        diagnostics=dict(
            same_nominals=sum(a.same_nominals for a in cases),
            cash_months=sum(not a.ready for a in cases),
            cash_months_with_exit=sum(not a.ready and a.forced_exit for a in cases),
            stress_new_shortage=sum(_gap(a.packages["original"]["base"]) <= EPS
                                    < _gap(a.packages["stress"]["base"]) for a in cases),
            stress_larger_fraction=sum(
                o is not None and s is not None and s - o > EPS
                for a in cases
                for o, s in [(a.packages["original"]["base"]["fraction"], a.packages["stress"]["base"]["fraction"])]
            ),
        ),
    )


def number(value, digits=2):
    if value is None:
        return "-"
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")


def section(result):
    scope = result["scope"]
    all_arms = {(r["scenario"], r["arm"]): r for r in result["arm_counts"]}
    money = {r["scenario"]: r for r in result["monetary"]}
    paired = {(r["scenario"], r["transfers"]): r for r in result["pair_counts"]}
    original, stress = (all_arms[k, "base"] for k in SCENARIOS)
    o, s = (money[k] for k in SCENARIOS)
    ready = result["diagnostics"]
    lines = [
        "# Сколько выручки нужно до покупки при тех же сделках",
        "",
        f"На {scope['months']} разовых пакетах B исходная касса покрыла покупки без выручки "
        f"на {original['funded_without_proceeds']} датах при 3 б.п. без смещения и "
        f"на {stress['funded_without_proceeds']} при 10 б.п. комиссии и 10 б.п. смещения против счета. "
        f"Средняя необходимая доля чистой выручки по всем датам составила "
        f"{number(o['mean_fraction_pct'], 4)}% в исходных ценах и "
        f"{number(s['mean_fraction_pct'], 4)}% в стрессовых. "
        f"При полной доступности выручки число дефицитов равно "
        f"{original['impossible_with_all_proceeds']} и {stress['impossible_with_all_proceeds']} соответственно",
        "",
        "| Сценарий | Касса до покупки, б.п. | Покупки с расходами, б.п. | Чистые продажи, б.п. | Нехватка без выручки, б.п. | Необходимая доля выручки, % |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for plan, title in (("original", "3 б.п. без смещения"), ("stress", "10 б.п. плюс смещение 0,10%")):
        row = money[plan]
        values = " | ".join(number(row[f"mean_{key}_capital_bp"]) for key in CAPITAL)
        lines.append(f"| {title} | {values} | {number(row['mean_fraction_pct'], 4)} |")
    lines += [
        "",
        "Денежные суммы выражены в базисных пунктах входящего капитала B. "
        "Средние берутся по всем переходам, включая нулевую потребность. "
        "Последний столбец использует чистую выручку конкретного месяца как знаменатель. "
        "Порог рассчитывается на каждой дате до усреднения. При цене покупки R и исходной кассе C "
        "нехватка равна положительной части R − C. Делим ее на чистую выручку Y, если она положительна "
        "и покрытия хватает. Нулевой нехватке соответствует порог ноль. Положительная нехватка "
        "при нулевой или недостаточной выручке означает невозможность пакета",
        "",
        f"У всех шести целей покупки и продажи сохранились в пределах допуска на "
        f"{ready['same_nominals']} датах. При одних и тех же ставках исходная касса, платеж за покупки "
        "и чистая выручка определяются только их суммами. Поэтому смена пропорций внутри стороны "
        "не устраняет кассовый дефицит. "
        f"Число новых существенных дефицитов без выручки при стрессе равно "
        f"{ready['stress_new_shortage']}. "
        f"Необходимая доля чистой выручки выросла на {ready['stress_larger_fraction']} датах",
        "",
        "| Тариф и цены | Переносы hist и equal | Оба пакета проходят без выручки | Оба проходят с полной выручкой |",
        "| --- | ---: | ---: | ---: |",
    ]
    for plan, title in (("original", "Исходные"), ("stress", "Стрессовые")):
        for threshold, desc in (("positive", "T > 0"), ("material", "T > 1e-10")):
            row = paired[plan, threshold]
            lines.append(f"| {title}, {desc} | {row['moves']} | {row['both_without_proceeds']} | "
                         f"{row['both_with_all_proceeds']} |")
    lines += [
        "",
        f"В {ready['cash_months']} месяцах выбора акций не было. "
        f"Число таких месяцев с обязательным выходом из прежнего состава равно {ready['cash_months_with_exit']}. "
        "Покупки равны нулю, чистая выручка считается по ставкам сценария. "
        "Если продаж нет, исходная касса либо покрывает покупку целиком, либо пакет "
        "нельзя профинансировать доступной выручкой",
        "",
        "Вымышленный пример. При кассе 25 000 USD и фиксированных покупках 34 000 USD и продажах "
        "30 000 USD в стрессовых ценах нужно заплатить 34 068,034 USD. Чистая выручка равна "
        "29 940,03 USD, поэтому до покупки нужна доля 30,29% этой выручки. Уменьшение одной покупки "
        "и увеличение другой на ту же величину оставляет порог прежним",
        "",
        "Это проверка кассы для разовых замен на прежнем состоянии B. Фактическое подтверждение "
        "продаж, зачисление, расходуемость денег и выполнимость биржевой заявки остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8",
    )
    for table in ("arm_counts", "pair_counts", "monetary"):
        rows = result[table]
        with (out / f"{table}.csv").open("w", newline="", encoding="utf-8") as file:
            csv_writer = csv.DictWriter(file, fieldnames=tuple(rows[0]))
            csv_writer.writeheader()
            csv_writer.writerows(rows)
    (out / "section.md").write_text(section(result), encoding="utf-8")


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r143 import feed
    from threadpoolctl import threadpool_limits

    out.mkdir()
    scope = dict.fromkeys(("months", "ready", "matched", "material"), 0)
    with threadpool_limits(limits=1):
        try:
            if feed.FEE != SCENARIOS["original"][0] or feed.EPS != EPS:
                raise ValueError("FEED_CONTRACT")
            result = summarize(feed.walk(data), feed, scope)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            reason = str(error) if str(error) in {
                "RATE", "OPENING_CASH", "NOMINAL_INVARIANCE", "CASH_REFERENCE",
                "CASH_IDENTITY", "CASH_EXIT", "DUPLICATE_SIGNAL", "BASE_SHORTAGE_COUNT", "FEED_CONTRACT",
            } else type(error).__name__
            stop = dict(status="STOP", reason=reason, scope=scope, actual_settlement="UNKNOWN")
            (out / "summary.json").write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
            (out / "section.md").write_text(
                f"# STOP\n\nРасчет остановлен при проверке {reason}. Результат UNKNOWN\n", encoding="utf-8",
            )
            raise SystemExit(1) from None
    write(out, result)


if __name__ == "__main__":
    main()
