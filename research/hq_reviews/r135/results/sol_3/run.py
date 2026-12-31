"""Агрегаты разовых переводов на сохраненных входящих состояниях H."""

import csv
from dataclasses import dataclass
import json
from math import fsum, isfinite
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r135.results.sol_3.api import FEE, MAX_STRESS, TOL, _assessment


METHODS = ("logit", "low_vol", "tenure")
RATES = (0.001, 0.005)
WINDOWS = ("strict", "later", "all")
PUBLIC_SUPPORT = 5


@dataclass(frozen=True)
class Slice:
    nav: float | None
    next_ready: bool | None
    prior: str
    results: dict


def counters():
    return dict.fromkeys((
        "signals", "ready", "strict_signals", "strict_ready", "strict_rank_ok", "strict_link_ok",
    ), 0)


def collect(rows, strict_end, scope=None):
    if scope is None:
        scope = counters()
    windows = {"strict": [], "later": []}
    for row in rows:
        strict = row["end"] <= strict_end
        scope["signals"] += 1
        scope["ready"] += int(row["ready"])
        if strict:
            scope["strict_signals"] += 1
            scope["strict_ready"] += int(row["ready"])
            scope["strict_rank_ok"] += int(row["rank_ok"])
            scope["strict_link_ok"] += int(row["link_ok"])
        if not row["link_ok"]:
            continue
        order = row["order"]
        nav = order.get("nav")
        if nav is not None and (not isfinite(nav) or nav <= 0):
            raise ValueError("NAV")
        observation = Slice(
            nav, row["next_ready"], order["prior"],
            {name: _assessment(row, name) for name in METHODS},
        )
        windows["strict" if strict else "later"].append(observation)
    windows["all"] = windows["strict"] + windows["later"]
    return scope, windows


def support(window, name, slices):
    probes = [s.results[name] for s in slices]
    results = [z for z, _ in probes]
    moved = [(z, heads) for z, heads in probes if z["moved"] > 0]
    cash = [z["cash"] for z in results if z["cash"] is not None]
    money = [z["money_limit"] for z, _ in moved if z["money_limit"] is not None]
    exposure = [z["exposure_limit"] for z, _ in moved if z["exposure_limit"] is not None]
    future = [z["break_even"] for z, _ in moved if z["break_even"] is not None]
    binding = [heads for z, heads in moved if z["exposure_limit"] is not None
               and z["exposure_limit"] < MAX_STRESS]
    return dict(
        window=window, method=name, eligible=len(results), moved=len(moved),
        tiny_move=sum(z["moved"] <= TOL for z, _ in moved), no_move=len(results) - len(moved),
        flat_prior=sum(s.prior == "FLAT" for s in slices),
        next_ready=sum(s.next_ready is True for s in slices),
        next_rejected=sum(s.next_ready is False for s in slices),
        next_unknown=sum(s.next_ready is None for s in slices),
        cash_known=len(cash), cash_unknown=len(results) - len(cash),
        cash_min_pct=round(100 * min(cash), 4) if cash else None,
        cash_negative_machine=sum(c < 0 for c in cash),
        cash_near_zero=sum(abs(c) <= TOL for c in cash),
        money_limit_known=len(money), money_limit_at_100bp=sum(v == MAX_STRESS for v in money),
        exposure_limit_known=len(exposure), exposure_limit_at_100bp=sum(v == MAX_STRESS for v in exposure),
        exposure_limit_median_bp=round(10000 * median(exposure), 2) if exposure else None,
        exposure_limit_zero=sum(v == 0 for v in exposure),
        exposure_negative_machine=sum(h[0] is not None and min(h) < 0 for _, h in moved),
        exposure_zero_band=sum(h[0] is not None and abs(min(h)) <= TOL for _, h in moved),
        issuer_binds=sum(i < e for i, e in binding), equity_binds=sum(e < i for i, e in binding),
        both_bind=sum(i == e for i, e in binding),
        future_known=sum(z["future_saving"] is not None for z in results),
        future_unknown=sum(z["future_saving"] is None for z in results),
        future_unknown_with_next=sum(
            s.next_ready is not None and z["future_saving"] is None
            for s, z in zip(slices, results, strict=True)
        ),
        break_even_known=len(future), break_even_positive=sum(v > 0 for v in future),
        break_even_zero=sum(v == 0 for v in future), break_even_negative=sum(v < 0 for v in future),
        positive_joint_premium=sum(
            z["break_even"] is not None and z["break_even"] > 0
            and z["money_limit"] is not None and z["money_limit"] > 0
            and z["exposure_limit"] is not None and z["exposure_limit"] > 0
            for z, _ in moved
        ),
    )


def stress(window, name, slices, rate):
    counts = dict.fromkeys((
        "moved", "cash_known", "cash_ok", "exposure_known", "exposure_ok",
        "joint_known", "joint_ok", "cash_ok_exposure_fail", "break_even_known",
        "saving_covers", "all_three_known", "all_three_ok",
        "cash_pass_in_zero_band", "exposure_pass_in_zero_band",
    ), 0)
    for s in slices:
        z, heads = s.results[name]
        if z["moved"] == 0:
            continue
        m, e, b = (z[k] for k in ("money_limit", "exposure_limit", "break_even"))
        cash_ok = m is not None and rate <= m
        exposure_ok = e is not None and rate <= e
        counts["moved"] += 1
        counts["cash_known"] += m is not None
        counts["cash_ok"] += cash_ok
        counts["exposure_known"] += e is not None
        counts["exposure_ok"] += exposure_ok
        counts["joint_known"] += m is not None and e is not None
        counts["joint_ok"] += cash_ok and exposure_ok
        counts["cash_ok_exposure_fail"] += cash_ok and e is not None and not exposure_ok
        counts["break_even_known"] += b is not None
        counts["saving_covers"] += b is not None and rate <= b
        counts["all_three_known"] += m is not None and e is not None and b is not None
        counts["all_three_ok"] += cash_ok and exposure_ok and b is not None and rate <= b
        counts["cash_pass_in_zero_band"] += cash_ok and 0 < z["cash"] <= TOL
        counts["exposure_pass_in_zero_band"] += exposure_ok and 0 < min(heads) <= TOL
    return dict(window=window, method=name, stress_bp=round(10000 * rate), **counts)


def matched(slices):
    return [s for s in slices if s.nav is not None and all(
        s.results[name][0]["future_saving"] is not None for name in METHODS
    )]


def _usd_terms(name, common):
    for s in common:
        z = s.results[name][0]
        yield s.nav * z["future_saving"], s.nav * (z["moved"] * (1.0 + FEE))


def _small_support(name, common):
    terms = list(_usd_terms(name, common))
    return any(0 < n < PUBLIC_SUPPORT for n in (
        len(terms), sum(saving != 0 for saving, _ in terms), sum(slope > 0 for _, slope in terms),
    ))


def economics(window, name, common, withheld=False):
    terms = list(_usd_terms(name, common))
    numerator = fsum(saving for saving, _ in terms)
    denominator = fsum(slope for _, slope in terms)
    return dict(
        window=window, method=name, common=len(common),
        common_next_ready=sum(s.next_ready is True for s in common),
        common_moved=sum(slope > 0 for _, slope in terms),
        nonzero_saving=sum(saving != 0 for saving, _ in terms),
        status="SUPPRESSED" if withheld else ("OK" if denominator else "UNKNOWN"),
        common_nav_usd=round(fsum(s.nav for s in common), 2) if common and not withheld else None,
        saving_usd=round(numerator, 2) if common and not withheld else None,
        usd_per_unit_rate=round(denominator, 2) if common and not withheld else None,
        stress_10bp_usd=round(denominator * 0.001, 2) if common and not withheld else None,
        stress_50bp_usd=round(denominator * 0.005, 2) if common and not withheld else None,
        break_even_bp=round(10000 * numerator / denominator, 2) if denominator and not withheld else None,
    )


def summarize(rows, strict_end, *, scope=None):
    scope, windows = collect(rows, strict_end, scope)
    common = {key: matched(slices) for key, slices in windows.items()}
    supports, stresses, monetary = [], [], []
    for name in METHODS:
        withheld = {key: _small_support(name, common[key]) for key in ("strict", "later")}
        withheld["all"] = any(withheld.values())
        for key in WINDOWS:
            slices = windows[key]
            supports.append(support(key, name, slices))
            stresses.extend(stress(key, name, slices, rate) for rate in RATES)
            monetary.append(economics(key, name, common[key], withheld[key]))
    return dict(
        status="OK", actual_settlement="UNKNOWN", scope=scope,
        support=supports, stress=stresses, economics=monetary,
    )


def _ru(value, digits=2):
    if value is None:
        return "-"
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")


def section(result):
    scope = result["scope"]
    support_rows = {r["method"]: r for r in result["support"] if r["window"] == "strict"}
    stress_rows = {(r["method"], r["stress_bp"]): r for r in result["stress"] if r["window"] == "strict"}
    economy = {(r["window"], r["method"]): r for r in result["economics"]}
    first = support_rows["logit"]
    logit = economy["strict", "logit"]
    logit_10 = stress_rows["logit", 10]
    logit_50 = stress_rows["logit", 50]
    joint_10 = logit_10["joint_ok"] - logit_10["exposure_pass_in_zero_band"]
    joint_50 = logit_50["joint_ok"] - logit_50["exposure_pass_in_zero_band"]
    full_logit = next(r for r in result["support"] if r["window"] == "all" and r["method"] == "logit")
    lines = [
        "# Допустимая доплата при переносе части покупки",
        "",
        f"На строгом участке до 28.06.2019 было {scope['strict_signals']} сигналов, "
        f"из них {scope['strict_ready']} допущены и {scope['strict_link_ok']} допущены после прогрева прогноза связи. "
        f"Логистика дала {first['moved']} переводов. При ухудшении цены перемещенной части на 10 б.п. "
        f"касса выдержала {logit_10['cash_ok']} из {logit_10['cash_known']} проверяемых переводов, "
        f"а по машинному запасу касса и весовые лимиты вместе выдержали {logit_10['joint_ok']} "
        f"из {logit_10['joint_known']}. В {logit_10['cash_ok_exposure_fail']} случаях на 10 б.п. "
        "положительный модельный остаток сочетался с выходом за весовой лимит. При обнулении "
        f"запаса в пределах численного допуска оба условия выдержали {joint_10} из {logit_10['joint_known']} "
        f"переводов при 10 б.п. и {joint_50} из {logit_50['joint_known']} при 50 б.п.",
        "",
        "После исходных продаж, включая выходы из прежнего состава, покупок и комиссии остаток сверяется "
        "с разностью между капиталом после комиссии и стоимостью акций. Доплата за перенос доли d "
        "при смещении s равна d × s × (1 + 0,0003) входящего капитала. Она уменьшает свободный остаток "
        "и капитал, используемый в знаменателе весов. На исходных отметках равенство граничному весу допустимо",
        "",
        "Из исходных лимитов следует общий запас по модельной кассе. Продажи составляют не более 100% "
        "входящего капитала, покупки - не более 80%, поэтому начальная комиссия не превышает 0,054%. "
        "Модельный остаток составляет не менее 20% капитала после комиссии. Ухудшение 100 б.п. "
        "на максимальном переводе в 1% капитала расходует не более 0,010003% входящего капитала, "
        "включая добавочную комиссию. "
        f"На строгих датах минимальный расчетный остаток составил {_ru(first['cash_min_pct'], 4)}% "
        "входящего капитала. В примере со счетом 100 000 USD перевод 1% стоимости счета при 10 б.п. "
        "требует доплаты 1,0003 USD. Если новый выпуск уже занимает ровно 10% капитала после комиссии, "
        "любой положительный расход понижает знаменатель и выводит его вес за лимит",
        "",
        "| Правило | Переводы | Запас по весам 0 б.п. | Касса и лимиты при 10 б.п. по машинному запасу | При 50 б.п. | Общие даты для USD | Экономия, USD | Безразличие, б.п. |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name in METHODS:
        s, a, b = support_rows[name], stress_rows[name, 10], stress_rows[name, 50]
        e = economy["strict", name]
        lines.append(
            f"| {name} | {s['moved']} | {s['exposure_limit_zero']}/{s['exposure_limit_known']} | "
            f"{a['joint_ok']}/{a['joint_known']} | {b['joint_ok']}/{b['joint_known']} | "
            f"{e['common']} | {_ru(e['saving_usd'])} | {_ru(e['break_even_bp'])} |"
        )
    later = economy["later", "logit"]
    full = economy["all", "logit"]
    lines += [
        "",
        "Экономия относительно keep относится к одной условной продаже на следующем сигнале. "
        "Берем разность стоимостей непереносимых позиций после месячного изменения цены и умножаем на 3 б.п. "
        "Для агрегатного порога делим сумму экономии в USD на сумму доплат в USD на единицу смещения цены. "
        f"У логистики на {logit['common']} общих датах числитель равен {_ru(logit['saving_usd'])} USD, "
        f"а доплата уже при 10 б.п. равна {_ru(logit['stress_10bp_usd'])} USD. "
        f"На этой ставке экономия покрывает доплату у {logit_10['saving_covers']} из "
        f"{logit_10['break_even_known']} переводов с известным исходом. "
        f"Положительная индивидуальная ставка безразличия есть у {first['break_even_positive']} из "
        f"{first['break_even_known']} переводов с известным исходом. "
        f"По машинным остаткам положительная доплата одновременно покрывается будущей экономией "
        f"и укладывается в оба лимита у {first['positive_joint_premium']} переводов. "
        "Будущая экономия в текущем месяце остается вне кассы",
        "",
        f"На позднем участке условная экономия логистики на {later['common']} общих датах "
        f"соответствует порогу {_ru(later['break_even_bp'])} б.п., по всем датам порог "
        f"равен {_ru(full['break_even_bp'])} б.п. "
        f"Общий отказ следующего состава отмечен на {first['next_rejected']} строгих датах. "
        f"На всем горизонте для logit экономия неизвестна на "
        f"{full_logit['future_unknown']} допущенных датах, в том числе на "
        f"{full_logit['future_unknown_with_next']} датах с известным следующим составом. "
        "При нулевом действии и известном следующем составе вклад равен нулю. "
        "Пропуск цены при ненулевом коэффициенте и пропуск следующего состава сохраняют UNKNOWN",
        "",
        f"У logit {first['exposure_zero_band']} переводов попали в полосу 1e-10 входящего капитала "
        "около нулевого запаса по экспозиции. "
        f"До обрезания {first['exposure_negative_machine']} остатков были отрицательными внутри допуска. "
        f"Размер перевода не превышал 1e-10 входящего капитала у {first['tiny_move']} переводов. "
        "Деление малого остатка на малый перевод может завысить практическую оценку допустимой ставки. "
        "Допуск используется для сверки входных долей. В таблицах ставки округлены до сотых б.п.",
        "",
        "Это разовые контрасты на одних и тех же входящих состояниях H, с исходными отметками "
        "и выбором по информации до конца оцениваемого месяца. Доступность денег к подаче, фактическое "
        "исполнение, сроки расчетов и влияние на непрерывную траекторию UNKNOWN. Порог описывает "
        "только цену перемещенной части и экономию комиссии за условный обязательный выход",
    ]
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    for table in ("support", "stress", "economics"):
        with (out / f"{table}.csv").open("w", newline="", encoding="utf-8") as file:
            rows = result[table]
            writer = csv.DictWriter(file, fieldnames=tuple(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    (out / "section.md").write_text(section(result), encoding="utf-8")


def no_predictions(_signal):
    return {}


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r135 import feed
    from threadpoolctl import threadpool_limits

    out.mkdir()
    scope = counters()
    with threadpool_limits(limits=1):
        try:
            if feed.FEE != FEE:
                raise ValueError("FEE_CONTRACT")
            result = summarize(feed.walk(data, no_predictions), feed.STRICT_END, scope=scope)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            stop = dict(status="STOP", reason=type(error).__name__, actual_settlement="UNKNOWN",
                        scope_status="PREFIX_ONLY", scope=scope)
            (out / "summary.json").write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
            (out / "section.md").write_text(
                "# STOP\n\nРасчет остановлен при проверке входа. Итоговые ставки UNKNOWN\n", encoding="utf-8",
            )
            raise
    write(out, result)


if __name__ == "__main__":
    main()
