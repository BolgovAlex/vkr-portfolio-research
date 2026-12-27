"""Доказательные и денежные контроли на искусственных состояниях"""

import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path
import sys
from typing import Any


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import ACTIVE_COUNT, CENT_MICRO, FEE_BP, STOCK_FRACTION, decide, package, read_request, share_targets
from cases import MICRO, synthetic_cases


REVISION = "b39739e74720a76465a966dc9273f1973b9159bd"
BP = 10_000


def verify_inputs(root):
    versions = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, relative = line.split(maxsplit=1)
        actual = sha256((root / relative).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"{relative} - другой SHA-256")
        versions[relative] = actual
    return versions


def snapshot_weights(state, quantities):
    """Переоценка статического пакета в отметках сигнала"""
    notionals = {sid: quantities[sid] * cents * CENT_MICRO for sid, cents in state.marks.items()}
    turnover_cents = sum(abs(quantity - state.stock.get(sid, 0)) * state.marks[sid]
                         for sid, quantity in quantities.items())
    fee = turnover_cents * FEE_BP
    nav = state.nav - fee
    weights = [F(notionals[sid] * BP, nav) for sid in sorted(state.active)]
    desired = STOCK_FRACTION[state.model] * BP / ACTIVE_COUNT
    return dict(
        mark_fee_micro=fee, mark_nav_micro=nav, risky_total_bp=str(F(sum(notionals.values()) * BP, nav)),
        active_spread_bp=str(max(weights) - min(weights)), min_active_bp=str(min(weights)),
        max_active_bp=str(max(weights)), max_deviation_from_equal_bp=str(max(abs(weight - desired) for weight in weights)),
    )


def comparison_row(name, fixture_index, state, policy, weight, targets, orders, reserved, raw_reserve, scale) -> dict[str, Any]:
    held = state.stock
    targets_by_sid = {sid: target["shares"] for sid, target in targets.items()}
    sent = dict.fromkeys(state.marks, 0) | {row["security_id"]: row["change"] for row in orders}
    after_cut = {sid: held.get(sid, 0) + change for sid, change in sent.items()}
    raw_metrics = snapshot_weights(state, targets_by_sid)
    cut_metrics = snapshot_weights(state, after_cut)
    return dict(
        case=name, fixture_index=fixture_index, policy=policy, nav_micro=state.nav, cash_micro=state.cash,
        unsettled_micro=state.unsettled, rights_micro=state.rights, target_weight_bp=str(F(weight) * BP),
        purchase_issues_cut=sum(targets_by_sid[sid] != after_cut[sid] for sid in targets_by_sid),
        raw_buy_shares=sum(max(0, target - held.get(sid, 0)) for sid, target in targets_by_sid.items()),
        sent_buy_shares=sum(max(0, change) for change in sent.values()),
        raw_reserve_micro=raw_reserve, reserve_micro=reserved, cash_left_at_reserve_micro=state.cash - reserved,
        cash_factor=str(scale), exits=sum(row["required_exit"] for row in orders),
        **{f"rounded_{key}": value for key, value in raw_metrics.items()},
        **{f"cash_cut_{key}": value for key, value in cut_metrics.items()},
    )


def build():
    fixture, comparison, examples = [], [], {}
    for name, request in synthetic_cases().items():
        answer = decide(request)
        fixture.append(dict(request=request, response=answer))
        examples[name] = answer
        if answer["status"] != "OK":
            continue
        state = read_request(request)
        evidence = answer["evidence"]
        comparison.append(comparison_row(
            name, len(fixture) - 1, state, "E_AFTER_FEE" if state.model == "E" else "C", evidence["target_weight_from_nav"],
            answer["targets"], answer["orders"], answer["reserve_micro"], evidence["reserve_before_cash_cut_micro"],
            evidence["buy_cash_factor"],
        ))
        if state.model == "E":
            flat_weight = F(1, 20)
            targets, _ = share_targets(state, flat_weight)
            orders, required, before, scale = package(state, targets)
            comparison.append(comparison_row(name, len(fixture) - 1, state, "E_BEFORE_FEE",
                                             flat_weight, targets, orders, required, before, scale))
    return fixture, comparison, examples


def pretty(number, places=2):
    value = F(number)
    with localcontext() as context:
        context.prec = 70
        decimal = D(value.numerator) / D(value.denominator)
        return format(decimal, f",.{places}f").replace(",", "\u00a0").replace(".", ",")


def usd(micro, places=2):
    return pretty(F(micro, MICRO), places)


def section(rows, examples):
    comparison = {(row["case"], row["policy"]): row for row in rows}
    initial = comparison["initial_e", "E_AFTER_FEE"]
    naive = comparison["initial_e", "E_BEFORE_FEE"]
    scarce = comparison["scarce_cash", "E_AFTER_FEE"]
    scarce_naive = comparison["scarce_cash", "E_BEFORE_FEE"]
    exit_order = next(row for row in examples["scarce_cash"]["orders"] if row["security_id"] == "EXIT")
    buy_order = next(row for row in examples["scarce_cash"]["orders"] if row["security_id"] == "S02")
    price_example = pretty(F(buy_order["limit_cents"], 100))
    price_next_cent = pretty(F(buy_order["limit_cents"] + 1, 100))
    scenarios = [("initial_e", "Первичное размещение"), ("lot_exact", "Целая цель"),
                 ("four_touches", "Четыре касания"), ("scarce_cash", "Ограниченная касса"),
                 ("zero_cash", "Нулевая касса")]
    table = []
    for case, label in scenarios:
        exact, flat = (comparison[case, rule] for rule in ("E_AFTER_FEE", "E_BEFORE_FEE"))
        table.append("| " + " | ".join([
            label, str(exact["raw_buy_shares"]), str(flat["raw_buy_shares"]), usd(exact["reserve_micro"]),
            usd(flat["reserve_micro"]), pretty(exact["rounded_active_spread_bp"]),
            pretty(exact["cash_cut_active_spread_bp"]), pretty(flat["cash_cut_active_spread_bp"]),
        ]) + " |")
    return f"""# Контроль равных вложений с комиссией и контроль хранения денег

Контроль E делит 80% капитала после модельных издержек поровну между 16 активными выпусками. Контроль C держит весь капитал в деньгах без процента. Оба используют собственный счет. Это позволяет отдельно проверить роль масштаба вложений и выбора состава в будущем сравнении стратегий США

## Точный расчет целевой доли

Пусть V - NAV до решения, cᵢ - доля текущей позиции активного выпуска в V, e - суммарная доля выбывших, f = 3/10 000. Обозначим A отношение капитала после комиссии к V и k = v/16, где v равно 0,8 для E или 0 для C. Денежная цель на выпуск равна kAV, оборот в долях V равен T(A) = e + Σ|kA − cᵢ|. Требуется A + fT(A) = 1

На допустимом счете e + Σcᵢ ≤ 1. При A = 0 левая часть не превосходит f, при A = 1 она не меньше единицы. Функция непрерывна, а внутри каждого интервала между изломами ее наклон не меньше 1 − fv > 0. Поэтому решение единственно и лежит в (0, 1]. При нулевом обороте A = 1. При старте без акций у E получается A = 1/(1 + fv) = 12 500/12 503, у C получается A = 1. При ненулевых позициях C дает A = 1 − f(e + Σcᵢ), а целевые количества равны нулю

При k > 0 изломы находятся в точках cᵢ/k. На интервале S обозначает сокращаемые позиции, B - увеличиваемые. Тогда T(A) = a + bA, где a = e + Σ(S)cᵢ − Σ(B)cᵢ и b = k(|B| − |S|). Корень на этом интервале равен (1 − fa)/(1 + fb). Все точки одного излома обрабатываются вместе. В точном касании вклад выпуска в оборот равен нулю при любой из двух смежных записей. Нулевая позиция входит в ветвь покупок для A > 0, полный выход добавляет в оборот всю прежнюю долю. В примере с четырьмя равными изломами NAV составляет 100 016,65 USD, оборот 55 500 USD, после комиссии остается ровно 100 000 USD

## Целые акции и доступная касса

Точная цель kAV/p для цены p округляется вниз до целой акции в рациональной арифметике. Разница между денежной целью kAV и стоимостью округленной позиции лежит в полуинтервале [0, p). При цене 100 USD и NAV 100 024 USD точная цель равна 50 акциям. На один микродоллар NAV ниже она дает 49 акций, на один микродоллар выше - 50 акций

Лимит покупки равен целой части 105% отметки в центах, лимит продажи - 95% с округлением вверх. Например, покупка S02 с отметкой 234,17 USD получает лимит {price_example} USD. Равная лимиту цена допустима, следующий неблагоприятный цент - {price_next_cent} USD. Резерв R складывается по всем покупкам при лимитной цене с комиссией. Если свободная касса K меньше R, каждую покупку умножаем на K/R и округляем вниз, продажи сохраняются в полном запланированном объеме. Такой резерв не может превышать K

Если из-за кассы по выпуску сокращено d акций относительно округленной цели, денежный недобор к непрерывной цели меньше (1 + d)p. Размах активных долей равен разнице между максимальной и минимальной стоимостью позиции, деленной на общий NAV. Отдельно оценены округленные цели и поданный пакет по одним и тем же отметкам сигнала с комиссией на их номинал. Так измеряется арифметический вклад целых лотов и резерва без перехода счета к новой сессии

| Искусственный счет | Целевые покупки E, шт. | Целевые покупки при 5% до комиссии, шт. | Резерв E, USD | Резерв при 5% до комиссии, USD | Размах E после округления, б.п. | Размах E после отсечки, б.п. | Размах при 5% до комиссии после отсечки, б.п. |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(table)}

При размещении 100 000 USD исходная цель 5% дает суммарную долю акций {pretty(naive["cash_cut_risky_total_bp"], 4)} б.п. после комиссии. Точная формула и целые лоты дают {pretty(initial["cash_cut_risky_total_bp"], 4)} б.п. по тем же отметкам. На счете с ограниченной кассой NAV составляет {usd(scarce["nav_micro"])} USD, включая {usd(scarce["rights_micro"])} USD прав и {usd(scarce["unsettled_micro"])} USD ожидаемой выручки. Резерв до отсечки составляет {usd(scarce["raw_reserve_micro"])} USD при свободной кассе {usd(scarce["cash_micro"])} USD. После отсечки резерв равен {usd(scarce["reserve_micro"])} USD и сохраняется обязательная продажа {abs(exit_order["change"])} акций. Размах активных долей вырос с {pretty(scarce["rounded_active_spread_bp"])} до {pretty(scarce["cash_cut_active_spread_bp"])} б.п. Назначение 5% до комиссии дает на этом счете {pretty(scarce_naive["cash_cut_active_spread_bp"])} б.п.

Проверка применима к модели расходов 3 б.п. и указанным правилам формирования пакета. Числа описывают искусственные закрытые счета и чувствительность фиксированных пакетов к округлению и кассе
"""


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def main(root, output):
    versions = verify_inputs(root)
    fixture, comparison, examples = build()
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / "fixture.json", fixture)
    with (output / "comparison.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(comparison[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(comparison)
    write_json(output / "receipt.json", dict(
        scope="SYNTHETIC_ONLY", base_revision=REVISION, input_sha256=versions,
        cases={name: answer["status"] for name, answer in examples.items()},
        annual={"status": "STOP", "last_common": "2020-04-30", "new_admission": "NOT_GRANTED"},
        strict={"status": "STOP", "first_unavailable_session": "2020-03-02"},
        empirical_control_results={"status": "UNKNOWN"},
    ))
    (output / "section.md").write_text(section(comparison, examples), encoding="utf-8")


if __name__ == "__main__":
    root_arg, output_arg = map(Path, sys.argv[1:])
    main(root_arg, output_arg)
