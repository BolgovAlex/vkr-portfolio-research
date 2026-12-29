"""Воспроизвести переходы, контроль остатков и экспозицию Sol 2."""

import argparse
import csv
from decimal import Decimal
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path


TASK = Path("research/hq_reviews/r105")
ROLE = Path(__file__).resolve().parent
BASE = "c149f0d5b86a157edb05fea0cfa69230edfce191"

STEP_FIELDS = (
    "case", "step", "status", "reason", "nav_before", "opening", "released", "pending_before", "reserve",
    "paid", "sales", "fee", "earned", "slippage", "revaluation", "cash_after", "claims_after", "nav_after",
)
POSITION_FIELDS = (
    "case", "step", "issue", "active", "selected", "old", "signal_mark", "target", "submitted", "limit",
    "next_price", "filled", "end_quantity", "close", "stock_value", "status",
)
EXPOSURE_FIELDS = ("phase", "nav", "stock", "max_issue", "slack80", "slack10", "stock_pct", "max_issue_pct")


def load(path):
    spec = spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def table(path, fields, records):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def step_row(case):
    ticket, detail, state = case["ticket"], case["detail"] or {}, case["state"]
    reason = case["error"]
    if detail.get("status") == "UNKNOWN":
        missing = sorted(issue for issue, value in state["marks"].items() if value is None)
        reason = "MISSING_CLOSE/" + ",".join(missing)
    return {
        "case": case["case"], "step": ticket["step"], "status": detail.get("status", "UNKNOWN"), "reason": reason,
        "nav_before": ticket["nav_before"], "opening": ticket["opening"],
        "released": ticket["opening"] - case["before"]["cash"], "pending_before": sum(ticket["pending"].values()),
        "reserve": ticket["package"]["reserve"], "sales": sum(detail["sales"].values()) if detail else None,
        **{field: detail.get(field) for field in ("paid", "fee", "earned", "slippage", "revaluation", "nav_after")},
        "cash_after": state["cash"] if state else None, "claims_after": sum(state["claims"].values()) if state else None,
    }


def position_rows(case, active):
    ticket, later, detail, state = (case[field] for field in ("ticket", "later", "detail", "state"))
    orders = ticket["package"]["orders"]
    for issue in sorted(ticket["old"].keys() | ticket["target"].keys()):
        quantity, limit = orders.get(issue, (0, 0))
        filled = detail["filled"].get(issue, 0) if detail else None
        ending = state["old"].get(issue, 0) if state else None
        close = later["close"].get(issue)
        stock = 0 if ending == 0 else None if ending is None or close is None else ending * close * 10_000
        status = "NO_ORDER" if not quantity else "UNKNOWN" if filled is None else "FILLED" if filled else "LIMIT_REFUSAL"
        yield {
            "case": case["case"], "step": ticket["step"], "issue": issue, "active": int(issue in active),
            "selected": int(issue in ticket["selected"]), "old": ticket["old"].get(issue, 0),
            "signal_mark": ticket["marks"][issue], "target": ticket["target"].get(issue, 0), "submitted": quantity,
            "limit": limit, "next_price": later["prices"].get(issue) if quantity else None, "filled": filled,
            "end_quantity": ending, "close": close, "stock_value": stock, "status": status,
        }


def percentage(part, nav):
    return f"{Decimal(part) * 100 / Decimal(nav):.4f}"


def exposure_row(name, values):
    return dict(phase=name, **values, stock_pct=percentage(values["stock"], values["nav"]),
                max_issue_pct=percentage(values["max_issue"], values["nav"]))


def money(value):
    return "UNKNOWN" if value is None else f"{Decimal(value) / 1_000_000:.6f}".replace(".", ",")


def presentation(summary):
    steps = summary["steps"]
    yes, no, wrap = (steps[key] for key in ("exit", "refusal", "wrap_after"))
    missing = summary["deletion_error_micro"]
    priority = summary["purchase_priority"]
    cap = summary["exposure"]
    rows = []
    for case, label in (("exit", "Продажа на шаге 1"), ("refusal", "Отказ на шаге 1"),
                        ("unknown_execution", "Пропуск цены исполнения на шаге 1"),
                        ("unknown_close", "Пропуск закрытия на шаге 1"), ("retry", "Повторная продажа на шаге 2")):
        row = steps[case]
        cells = [money(row[field]) for field in ("sales", "fee", "slippage", "revaluation", "earned", "nav_after")]
        rows.append("| " + " | ".join([label, *cells]) + " |")
    numbers = "\n".join(rows)
    before, after = cap["after_fills"], cap["close"]
    return f"""### Учет позиции после выхода из списка и концентрация после переоценки

При смене состава целевое количество выбывшей бумаги становится нулем, а остаток ведется до подтвержденного исполнения. В искусственной ленте из 600 постоянных ключей и 500 активных на сигнале T000 исключается на шаге 1 с входящим остатком 40 акций. Продажа по 7,19 USD дает чистое требование {money(yes['sales'])} USD. При контрольной цене 7,18 USD лимитная продажа отклоняется. Все 40 акций остаются на счете по отметке 7,38 USD и подаются повторно на шаге 2. Механическое удаление после отказа занизило бы NAV на {money(missing['refused_T000_at_close'])} USD

| Вариант | Выручка к расчету, USD | Комиссия, USD | Сдвиг цены, USD | Переоценка, USD | Новые права, USD | NAV на закрытии, USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
{numbers}

NAV на закрытии равен NAV на сигнале плюс переоценка конечных акций, минус сдвиг исполнений и комиссия, плюс новые права. В варианте продажи на шаге 1 эти слагаемые дают изменение на {money(yes['nav_after'] - yes['nav_before'])} USD. Остатки прав остаются в NAV по номиналу. Право T000 на 2,00 USD возникает на шаге 0, остается требованием на шаге 1 и входит в расходуемую кассу на шаге 2 по графику EVEN. Чистая выручка при повторной продаже T000 составляет {money(summary['retry_t000_sale_micro'])} USD и возникает как новое требование шага 2. При неизвестной цене продажи зависимый переход останавливается с UNKNOWN, а пропуск отметки при известном отказе сохраняет 40 акций и кассу {money(no['cash_after'])} USD с неизвестным NAV

При переходе 299 → 300 из списка одновременно уходят T598 и T599. Продажа девяти T598 приносит {money(wrap['sales'])} USD к расчету. Право по T598 на 0,81 USD продолжает учитываться. По второй бумаге сохраняются шесть акций. Удаление их из счета после отказа занизило бы оценку на {money(missing['refused_T599_at_close'])} USD

Покупки резервируются по возрастанию постоянного ключа. При кассе открытия {money(priority['opening'])} USD и цели купить три T002 сначала подаются две T002 с резервом {money(priority['package']['reserve'])} USD. Остаток {money(priority['ending_unreserved'])} USD мал для следующей целой акции. Попытка пропустить доступную T002, купить T004 раньше или взять третью T002 под предстоящую продажу отклоняется до исполнения

Для концентрации используются доли оценок в NAV. Запасы в десятикратном денежном масштабе равны $8V - 10S$ для акций в целом и $V - 10M$ для крупнейшей позиции, где $V$ - NAV, $S$ - стоимость акций, $M$ - максимальная стоимость одной позиции. В отдельном примере с восемью целями при сигнальных отметках после комиссии доли составляют {before['stock_pct'].replace('.', ',')}% и {before['max_issue_pct'].replace('.', ',')}%. При закрытии с теми же количествами они достигают {after['stock_pct'].replace('.', ',')}% и {after['max_issue_pct'].replace('.', ',')}%. Оба запаса меняют знак при переоценке. Этот результат требует проверки лимитов и на фактическом остатке счета

В архивной сводке штаба по 299 соседним решениям 1997-2021 из H60 исчезли 497 наблюдений, у 214 из них есть отметка закрытия. Это число пар даты и ключа кандидата. Выходы из списка и продажи TEST относятся к вымышленным данным. Подтвержденных лет управления на широком рынке США пока ноль, рыночный допуск STOP, рыночный результат UNKNOWN. [Архивная сводка штаба](../../../README.md#какие-позиции-могут-потребовать-управления-при-выходе)

[Переходы счета](steps.csv), [Позиции и заявки](positions.csv), [Экспозиция](exposure.csv)
"""


def build(repo, output):
    account, examples = (load(ROLE / f"{name}.py") for name in ("account", "examples"))
    fixture = load(repo / TASK / "fixture.py")
    early = examples.first_steps(account, fixture)
    wrap = examples.at_wrap(account, fixture)
    concentration, exposure = examples.concentration(account, fixture)
    priority = examples.priority(account, fixture)
    cases = {case["case"]: case for case in [*early, *wrap, concentration]}
    steps = {key: step_row(case) for key, case in cases.items()}
    active_by_step = {step: set(fixture.signal(step)["active"]) for step in (0, 1, 2, 299, 300)}
    exp_rows = {phase: exposure_row(phase, values) for phase, values in exposure.items()}

    def loss(case, issue):
        state = cases[case]["state"]
        return state["old"][issue] * state["marks"][issue] * 10_000

    def unexpected(*args):
        raise AssertionError("Ожидалась остановка до вызова функций решения")

    unresolved = cases["unknown_close"]["state"]
    summary = {
        "revision": BASE, "scope": "SYNTHETIC_ONLY", "market_admission": "STOP", "market_result": "UNKNOWN",
        "python": "CPython 3.13", "input_manifest_sha256": sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest(),
        "units": {"cash": "microUSD", "price": "cent", "position": "shares", "exposure_slack": "10 * microUSD"},
        "fixture": {"total_signals": 600, "issue_keys": 600, "active_per_signal": 500, "applied_steps": [0, 1, 2, 299, 300]},
        "steps": steps, "purchase_priority": priority, "exposure": exp_rows,
        "deletion_error_micro": {"refused_T000_at_close": loss("refusal", "T000"),
                                 "refused_T599_at_close": loss("wrap_after", "T599")},
        "retry_t000_sale_micro": cases["retry"]["detail"]["sales"]["T000"],
        "unresolved": {
            "execution": cases["unknown_execution"]["error"],
            "subsequent_plan": examples.capture(lambda: account.plan(unresolved, fixture.signal(2), "H", "EVEN",
                                                                     unexpected, unexpected, unexpected), "UNKNOWN"),
            "exposure": examples.capture(lambda: account.exposure(unresolved), "UNKNOWN"),
        },
        "states": {key: case["state"] for key, case in cases.items()},
    }

    output.mkdir(parents=True, exist_ok=True)
    table(output / "steps.csv", STEP_FIELDS, steps.values())
    table(output / "positions.csv", POSITION_FIELDS,
          (row for case in cases.values() for row in position_rows(case, active_by_step[case["ticket"]["step"]])))
    table(output / "exposure.csv", EXPOSURE_FIELDS, exp_rows.values())
    (output / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output / "section.md").write_text(presentation(summary), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.repo, args.output)
