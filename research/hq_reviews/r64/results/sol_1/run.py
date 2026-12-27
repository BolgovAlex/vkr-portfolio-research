"""Статическая граница по ценам сигнала и отдельные искусственные решения"""

import csv
from collections import defaultdict
from datetime import date
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path
import sys
from typing import Any


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import process
from bounds import BASIS_POINTS, STOCK_FRACTION, TOLERANCES, exact_threshold, panel_bounds, rounding_loss
from cases import CENT_MICRO, active_ids, decision_input, example, examples, signal_inputs


REVISION = "2e694e492278696b17703e91caca26b151fa272e"
SIGNALS = "research/hq_reviews/r64/panel/signals.csv"
MICRO = 1_000_000


def verify_inputs(root):
    versions = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, relative = line.split(maxsplit=1)
        actual = sha256((root / relative).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"{relative} - другой SHA-256")
        versions[relative] = actual
    return versions


def market_panel(root):
    """Только цена и принадлежность к дате сигнала, без формирования счета"""
    groups = defaultdict(list)
    with (root / SIGNALS).open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != ("signal", "security_id", "ordinal", "mark_cents"):
            raise ValueError("изменился заголовок панели сигналов")
        for row in reader:
            signal, sid = row["signal"], row["security_id"]
            ordinal, price = int(row["ordinal"]), int(row["mark_cents"])
            if date.fromisoformat(signal).isoformat() != signal or not sid or price <= 0:
                raise ValueError(f"{signal}/{sid} - неверная дата, ключ или цена")
            groups[signal].append((ordinal, sid, price))
    panels = {}
    for signal, entries in sorted(groups.items()):
        entries = sorted(entries)
        if [item[0] for item in entries] != list(range(1, 17)) or len({item[1] for item in entries}) != 16:
            raise ValueError(f"{signal} - другой состав активных выпусков")
        panels[signal] = [(sid, price) for _, sid, price in entries]
    if len(panels) != 12:
        raise ValueError("ожидается панель на 12 датах")
    return panels


def nominal_losses(request, response) -> dict[str, Any]:
    account, marks = request["account"], request["marks_cents"]
    nav, stock = account["nav_micro"], account["stock"]
    evidence = response["evidence"]
    capital, turnover = F(evidence["capital_ratio"]), F(evidence["turnover_ratio"])
    active = active_ids(request)
    targets = {sid: target["shares"] for sid, target in response["targets"].items()}
    quantity_changes = {row["security_id"]: row["change"] for row in response["orders"]}
    sent = {sid: stock.get(sid, 0) + quantity_changes.get(sid, 0) for sid in targets}
    raw_values = [targets[sid] * marks[sid] * CENT_MICRO for sid in active]
    sent_values = [sent[sid] * marks[sid] * CENT_MICRO for sid in active]
    target_value = STOCK_FRACTION * capital * nav
    fee_reduction = STOCK_FRACTION * (1 - capital) * nav
    rounding = target_value - sum(raw_values)
    funding = sum(raw_values) - sum(sent_values)
    if min(fee_reduction, rounding, funding) < 0 or fee_reduction + rounding + funding != STOCK_FRACTION * nav - sum(sent_values):
        raise ValueError("не сходится разложение рискованного номинала")
    return dict(
        signal=request["signal"], nav_micro=nav, free_cash_micro=evidence["cash_micro"],
        unsettled_micro=evidence["unsettled_micro"], rights_micro=evidence["rights_micro"],
        turnover_micro=str(turnover * nav), fee_micro=str((1 - capital) * nav),
        risky_nominal_reduction_fee_micro=str(fee_reduction), risky_nominal_loss_rounding_micro=str(rounding),
        risky_nominal_loss_funding_micro=funding, reserve_before_cash_cut_micro=evidence["reserve_before_cash_cut_micro"],
        reserve_micro=response["reserve_micro"], buy_cash_factor=evidence["buy_cash_factor"],
        required_exit_count=sum(order["required_exit"] for order in response["orders"]),
        active_spread_raw_bp=str(F((max(raw_values) - min(raw_values)) * BASIS_POINTS, nav)),
        active_spread_sent_bp=str(F((max(sent_values) - min(sent_values)) * BASIS_POINTS, nav)),
    )


def loss_bp(capital, price):
    return rounding_loss(capital, price) * BASIS_POINTS / capital


def synthetic_thresholds(snapshots):
    panels = {signal: [(sid, payload["marks_cents"][sid]) for sid in active_ids(payload)]
              for signal, payload in snapshots.items()}
    security_bounds, summaries = panel_bounds(panels)
    for row in security_bounds:
        exact, price, level = row["exact_min_capital_cents"], row["price_cents"], row["bps"]
        if not loss_bp(exact - 1, price) >= level > loss_bp(exact, price):
            raise ValueError("не выполнено строгое пересечение на искусственной отметке")
    for row in summaries:
        capital = row["sum_sufficient_min_capital_cents"]
        observed = sum(loss_bp(capital, price) for _, price in panels[row["signal"]])
        if observed >= row["bps"]:
            raise ValueError("не выполнена гарантия суммы")
        row["sum_observed_bp_at_bound"] = str(observed)
    signal = next(iter(panels))
    sid, price = max(panels[signal], key=lambda item: item[1])
    trace = []
    for level in TOLERANCES:
        exact = exact_threshold(price, level)
        for initial in (exact - 2, exact - 1, exact):
            trace.append(dict(signal=signal, security_id=sid, price_cents=price, bps=level,
                              capital_cents=initial, nominal_loss_cents=str(rounding_loss(initial, price)),
                              nominal_loss_bp=str(loss_bp(initial, price))))
    return summaries, trace


def synthetic_decisions(snapshots):
    signal_checks = []
    for signal, snapshot in snapshots.items():
        for model in ("E", "C"):
            answer = process(decision_input(model, signal, snapshot))
            if answer["status"] != "OK":
                raise ValueError(f"не принят закрепленный искусственный сигнал {model}/{signal}")
            signal_checks.append(dict(model=model, signal=signal, status=answer["status"],
                                      orders=len(answer["orders"]), reserve_micro=answer["reserve_micro"],
                                      capital_ratio=answer["evidence"]["capital_ratio"]))
    fixture, funding, statuses = [], [], {}
    for name, request in examples(snapshots).items():
        response = process(request)
        fixture.append(dict(request=request, response=response))
        statuses[name] = response["status"]
        if name in {"retained", "rotated", "limited"}:
            funding.append(dict(case=name, **nominal_losses(request, response)))
    return signal_checks, fixture, funding, statuses


def summary_bounds(issue_rows, signals):
    result = []
    for level in TOLERANCES:
        group = [row for row in signals if row["bps"] == level]
        exact = [row["any_issue_exact_min_capital_cents"] for row in group]
        summed = [row["sum_sufficient_min_capital_cents"] for row in group]
        slack = [row["one_lot_excess_cents"] for row in issue_rows if row["bps"] == level]
        result.append(dict(bps=level, exact_min=min(exact), exact_max=max(exact), sum_min=min(summed),
                           sum_max=max(summed), one_lot_excess_min=min(slack), one_lot_excess_max=max(slack)))
    return result


def pretty(number, places=2):
    value = F(number)
    with localcontext() as context:
        context.prec = 70
        rendered = format(D(value.numerator) / D(value.denominator), f",.{places}f")
    return rendered.replace(",", "\u00a0").replace(".", ",")


def usd(micro, places=2):
    return pretty(F(micro) / MICRO, places)


def interval(minimum, maximum):
    return f"{pretty(F(minimum, 100))} - {pretty(F(maximum, 100))}"


def section(bound_summary, trace, funding):
    table = []
    for row in bound_summary:
        table.append(
            f'| {row["bps"]} | {interval(row["exact_min"], row["exact_max"])} | '
            f'{interval(row["sum_min"], row["sum_max"])} | '
            f'{interval(row["one_lot_excess_min"], row["one_lot_excess_max"])} |'
        )
    witnesses = [row for row in trace if row["bps"] == 10]
    capitals = ", ".join(pretty(F(row["capital_cents"], 100)) for row in witnesses)
    ratios = ", ".join(pretty(row["nominal_loss_bp"], 7) for row in witnesses)
    retained, rotated, limited = funding
    extra_turnover = F(rotated["turnover_micro"]) - F(retained["turnover_micro"])
    extra_fee = F(rotated["fee_micro"]) - F(retained["fee_micro"])
    return f"""# Масштаб равнодолевого вложения и округление до акции

Равнодолевой контроль E отводит каждому из 16 активных выпусков 5% капитала после комиссии. Денежный контроль C держит средства без процентного дохода. При первом размещении из денег комиссия 3 б.п. оставляет долю капитала 12 500/12 503, поэтому целевой номинал одного выпуска равен aN, где a = 625/12 503 и N - стартовый капитал в центах

Недобор вложенного номинала при цене акции p равен aN − p⌊aN/p⌋. Он измеряет деньги, оставшиеся в кассе после округления, поэтому в день размещения сам по себе не уменьшает NAV. В последующие дни эффект для доходности зависит от движения цены недокупленных акций. Критерий b базисных пунктов относится к отношению этого номинала к стартовому капиталу

Пусть t = b/10 000. На участке с q целыми акциями нарушение строгой границы возможно при N ≥ qp/(a − t) и N < (q + 1)p/a. Последний возможный участок имеет индекс q + 1 = ⌈a/t⌉ − 1. В панели последний целый цент этого участка достигает или превышает порог. Поэтому следующий цент дает точную минимальную границу, которая действует для всех больших капиталов. Поскольку недобор строго меньше p, капитал ⌈p/t⌉ дает консервативную гарантию. Для суммы 16 недоборов достаточно ⌈Σp/t⌉

| Строгий порог, б.п. | Точная граница для любого выпуска по датам, USD | Достаточная граница для суммы 16 выпусков, USD | Избыток одноакционной границы по выпускам, USD |
| ---: | ---: | ---: | ---: |
{chr(10).join(table)}

Диапазоны рассчитаны по 192 отметкам на 12 датах сигнала США. Для каждой даты граница для отдельного выпуска взята по худшему из 16 выпусков. Это расчет свойства цены и шага лота при первоначальной доле, без перехода от одного сигнала к другому. Граница для суммы является достаточной, поскольку максимальные остатки отдельных выпусков могут приходиться на разные уровни капитала

На вымышленной отметке {witnesses[0]["security_id"]} с ценой {pretty(F(witnesses[0]["price_cents"], 100))} USD соседние уровни капитала {capitals} USD дали недобор {ratios} б.п. На участке с q > 0 отношение недобора к капиталу растет как a − qp/N. При переходе к следующей целой акции оно падает. Это объясняет немонотонность и показывает, зачем границу проверять для всех больших капиталов

На искусственном счете с NAV 100 000 USD замена одного активного выпуска повышает непрерывный оборот на {usd(extra_turnover)} USD и комиссию на {usd(extra_fee)} USD относительно сохранения прежнего состава на тех же отметках. В варианте с заменой снижение рискованного номинала через комиссию равно {usd(rotated["risky_nominal_reduction_fee_micro"])} USD, целые лоты добавляют недобор {usd(rotated["risky_nominal_loss_rounding_micro"])} USD. После округления размах долей составляет {pretty(rotated["active_spread_raw_bp"])} б.п. NAV при одинаковой непрерывной цели для всех 16 выпусков

При той же замене и том же NAV перенос денег из доступной кассы в очередь требований оставляет {usd(limited["free_cash_micro"])} USD свободных средств. Резерв снижается с {usd(limited["reserve_before_cash_cut_micro"])} до {usd(limited["reserve_micro"])} USD. Кассовая отсечка добавляет {usd(limited["risky_nominal_loss_funding_micro"])} USD недобора и увеличивает размах до {pretty(limited["active_spread_sent_bp"])} б.п. NAV. Право и ожидаемая выручка входят в NAV, а сегодняшние покупки обеспечиваются свободной кассой. Продажа выбывшего выпуска остается в пакете

Денежное разложение и проверка состава относятся к искусственным снимкам на даты решений. Рыночные результаты E и C требуют отдельного допуска и собственных счетов
"""


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write_table(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(root, output):
    versions = verify_inputs(root)
    issue_rows, signal_rows = panel_bounds(market_panel(root))
    stats = summary_bounds(issue_rows, signal_rows)
    profile = example()
    snapshots = signal_inputs(profile)
    bound_checks, trace = synthetic_thresholds(snapshots)
    signal_checks, fixture, funding, statuses = synthetic_decisions(snapshots)
    output.mkdir(parents=True, exist_ok=False)
    for name, rows in (
        ("issue_thresholds", issue_rows), ("signal_thresholds", signal_rows), ("practice_threshold_checks", bound_checks),
        ("practice_rounding", trace), ("practice_signals", signal_checks), ("practice_funding", funding),
    ):
        write_table(output / f"{name}.csv", rows)
    write_json(output / "fixture.json", fixture)
    write_json(output / "receipt.json", dict(
        base_revision=REVISION, input_sha256=versions,
        price_analysis={"status": "OK", "scope": "SIGNAL_PRICE_ONLY", "dates": len(signal_rows) // len(TOLERANCES),
                        "prices": len(issue_rows) // len(TOLERANCES), "ranges_cents": stats},
        practice={"status": "OK", "scope": "SYNTHETIC_ONLY", "calendar_sessions": len(profile.days),
                  "session_calls": 0, "independent_signal_requests": len(signal_checks), "cases": statuses},
        strict={"status": "STOP", "first_unavailable_session": "2020-03-02"},
        research_accounts={"status": "STOP", "last_common": "2020-04-30", "new_admission": "NOT_GRANTED"},
        empirical_control_results={"status": "UNKNOWN"},
    ))
    (output / "section.md").write_text(section(stats, trace, funding), encoding="utf-8")


if __name__ == "__main__":
    root_arg, output_arg = map(Path, sys.argv[1:])
    main(root_arg, output_arg)
