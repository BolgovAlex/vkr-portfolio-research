"""Сборка примеров, таблиц и экрана Sol 2."""

import argparse
import csv
from hashlib import sha256
import importlib.util
import json
from pathlib import Path


ROLE = Path(__file__).resolve().parent
TASK = "research/hq_reviews/r104"

TRANSITION_FIELDS = (
    "case", "month", "as_of_in", "model", "status", "reason", "nav_before", "opening", "confirmed",
    "pending_before", "reserve", "paid", "sale", "fee", "earned", "slippage", "revaluation",
    "nav_after", "cash_after", "claims_after", "as_of_out",
)
ORDER_FIELDS = (
    "case", "month", "issue", "mark", "old", "target", "submitted", "limit",
    "next_price", "quote_adverse_bp", "filled", "end_quantity", "close", "status",
)


def local_module(name):
    spec = importlib.util.spec_from_file_location(name, ROLE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def transition(case):
    ticket, detail, state = case["ticket"], case["detail"] or {}, case["state"]
    status = detail.get("status", "UNKNOWN")
    reason = case["error"]
    if status == "UNKNOWN" and state is not None:
        missing = [issue for issue, quantity, mark in zip(("A", "B"), state["old"], state["marks"])
                   if quantity and mark is None]
        reason = "MISSING_CLOSE/" + ",".join(missing)
    return {
        "case": case["key"], "month": ticket["month"], "as_of_in": case["before"]["as_of"],
        "model": ticket["model"], "status": status, "reason": reason, "nav_before": ticket["nav_before"],
        "opening": ticket["opening"], "confirmed": ticket["opening"] - case["before"]["cash"],
        "pending_before": sum(ticket["pending"].values()), "reserve": ticket["package"]["reserve"],
        **{field: detail.get(field) for field in ("paid", "sale", "fee", "earned", "slippage", "revaluation", "nav_after")},
        "cash_after": state["cash"] if state else None,
        "claims_after": sum(state["claims"].values()) if state else None,
        "as_of_out": state["as_of"] if state else None,
    }


def order_rows(case, screen):
    ticket, later, state, detail = (case[field] for field in ("ticket", "later", "state", "detail"))
    for i, issue in enumerate(("a", "b")):
        quantity = ticket["package"]["submitted"][i]
        quote = later[f"price_{issue}"]
        filled = detail["filled"][i] if detail else None
        status = "NO_ORDER" if not quantity else "UNKNOWN" if filled is None else "FILLED" if filled else "LIMIT_REFUSAL"
        edge = screen.relative(quantity, quote, ticket["marks"][i]).replace(",", ".")
        yield {
            "case": case["key"], "month": ticket["month"], "issue": f"TEST_{issue.upper()}",
            "mark": ticket["marks"][i], "old": ticket["old"][i], "target": ticket["target"][i],
            "submitted": quantity, "limit": ticket["package"]["limits"][i], "next_price": quote,
            "quote_adverse_bp": edge if quantity and quote is not None else None, "filled": filled,
            "end_quantity": state["old"][i] if state else None, "close": later[f"close_{issue}"], "status": status,
        }


def write_table(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def early_receipt(case, receipt):
    ticket = case["ticket"]
    package = ticket["package"]
    cost = package["limits"][0] * 10_003
    desired = ticket["target"][0] - ticket["old"][0]
    fabricated_opening = ticket["opening"] + receipt
    fictitious_quantity = min(desired, fabricated_opening // cost)
    return dict(case=case["key"], incoming_cash=ticket["opening"], premature_receipt=receipt,
                fictitious_opening=fabricated_opening, payable_quantity=package["submitted"][0],
                fictitious_quantity=fictitious_quantity, fictitious_reserve=fictitious_quantity * cost,
                shortfall_without_receipt=max(0, fictitious_quantity * cost - ticket["opening"]))


def section(records, premature, relative_bp, money):
    dec, jan = records["december"], records["january"]
    refusal, delay = records["limit_refusal"], records["delayed_right"]
    right, sale = premature
    return f"""### Заявка до исполнения и оценка после исполнения

Изменение стоимости счета распадается на четыре наблюдаемых слагаемых. Если $q_i$ - акции до сделки, $x_i$ - исполненное изменение, $m_i$ - сигнальная отметка, $p_i$ - цена исполнения и $c_i$ - отметка закрытия, то

$$
V_{{кон}} = V_{{сиг}} + \\sum_i(q_i+x_i)(c_i-m_i)
- \\sum_i x_i(p_i-m_i) - F + D
$$

Все ценовые разности в формуле выражены в USD на акцию. $F$ - комиссия по исполненным объемам, $D$ - новые дивидендные права на прежний остаток. Стоимость счета включает акции, кассу и требования по номиналу. Только подтвержденные поступления увеличивают расходуемую кассу на сигнале. Продажа переводит стоимость исполненного объема в требование за вычетом комиссии

На учебной границе декабря 2019 подтвержденный приход составил {money(dec['confirmed'])} USD, а касса открытия - {money(dec['opening'])} USD. Две акции TEST_B проданы по 23,17 USD при отметке 23,19 USD. С учетом стороны продажи ухудшение составило {relative_bp} б.п., или {money(dec['slippage'])} USD. Комиссия {money(dec['fee'])} USD и переоценка {money(dec['revaluation'])} USD учтены отдельно. Чистая выручка {money(dec['sale'])} USD и новые права {money(dec['earned'])} USD остаются требованиями на декабрьском закрытии. NAV закрытия {money(dec['nav_after'])} USD совпадает с NAV январского сигнала после загрузки состояния

| Январский вариант | Касса на сигнале, USD | Подано A, шт | Исполнено A, шт | Переоценка, USD | NAV на закрытии, USD |
| --- | ---: | ---: | ---: | ---: | ---: |
| Цена 11,71 USD на лимите | {money(jan['opening'])} | 5 | 5 | {money(jan['revaluation'])} | {money(jan['nav_after'])} |
| Следующая цена 11,72 USD | {money(refusal['opening'])} | 5 | 0 | {money(refusal['revaluation'])} | {money(refusal['nav_after'])} |
| Выплата по B задержана | {money(delay['opening'])} | 4 | 4 | {money(delay['revaluation'])} | {money(delay['nav_after'])} |
| Цена исполнения отсутствует | {money(jan['opening'])} | 5 | UNKNOWN | UNKNOWN | UNKNOWN |
| Отметка закрытия A отсутствует | {money(jan['opening'])} | 5 | 5 | UNKNOWN | UNKNOWN |

Касание лимита 11,71 USD дает резерв и расход {money(jan['paid'])} USD с комиссией, кассу закрытия {money(jan['cash_after'])} USD и NAV {money(jan['nav_after'])} USD. При цене 11,72 USD тот же пакет дает известный отказ. При пропуске цены неизвестны исход пакета и состояние счета после сделки. При пропуске отметки закрытия сохранены семь акций A, касса {money(jan['cash_after'])} USD и прежние непогашенные требования. Переоценка и NAV остаются UNKNOWN

Задержка права на {money(right['premature_receipt'])} USD сохраняет NAV до решения и цель в семь акций. Расходуемая касса уменьшается до {money(right['incoming_cash'])} USD, допустимая покупка - с пяти акций до четырех. Ошибочный учет права в кассе разрешил бы пятую акцию с нехваткой {money(right['shortfall_without_receipt'])} USD. В другом варианте декабрьская продажа B отклонена. Если на январском сигнале потратить выручку {money(sale['premature_receipt'])} USD от еще не исполненной январской продажи B, расчет ошибочно разрешит {sale['fictitious_quantity']} акции A при {sale['payable_quantity']} допустимой. Резерв для четырех акций превышает подтвержденную кассу на {money(sale['shortfall_without_receipt'])} USD

Архивная сводка штаба дает 284 ключа H60 без конечной отметки из 113 429 за 1997-2021 годы. Последствия для конкретного счета зависят от остатка после исполнений. Нулевой остаток оценивается в ноль даже при пропуске отметки. При ненулевом остатке пропуск цены закрытия делает NAV неизвестным даже при точном учете денег. Учебные заявки основаны на заранее заданных ответах функций. [Сводка штаба](../../../README.md#два-разных-источника-неопределенности)

Область результата - изолированные переходы декабря 2019 и января 2020 на вымышленных TEST_A и TEST_B с заданными ответами функций. Полный учебный календарь оставлен общей сборке. Рыночный допуск STOP, рыночная доходность UNKNOWN

[Переходы](transitions.csv), [Заявки и исполнения](orders.csv), [Автономный экран](demo.html)
"""


def build(repo, output):
    account, examples, screen = (local_module(name) for name in ("account", "examples", "screen"))
    output.mkdir(parents=True, exist_ok=True)
    cases, wrong_fee = examples.build_examples(account, repo, output / "checkpoint.json")
    by_key = {case["key"]: case for case in cases}
    records = {case["key"]: transition(case) for case in cases}
    dec, jan = by_key["december"], by_key["january"]
    if dec["detail"]["nav_after"] != jan["ticket"]["nav_before"]:
        raise AssertionError("Переход через декабрь меняет NAV до новой переоценки")
    premature = [
        early_receipt(by_key["delayed_right"], dec["state"]["claims"]["2019-12/B"]),
        early_receipt(by_key["current_sale"], by_key["current_sale"]["detail"]["sale"]),
    ]
    relative_bp = screen.relative(-2, dec["later"]["price_b"], dec["ticket"]["marks"][1])
    summary = {
        "revision": "abe9b4b8effe32f02f5b290f4a19a17b3858c54e", "scope": "SYNTHETIC_ONLY",
        "python": "CPython 3.13", "input_manifest_sha256": sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest(),
        "units": {"money": "microUSD", "prices": "cent", "shares": "integer"},
        "market_execution": "STOP", "market_result": "UNKNOWN",
        "contract": {"close_to_next_signal": True, "unknown_price": by_key["unknown_execution"]["error"],
                     "wrong_fee": wrong_fee, "december_restored": jan["before"] == dec["state"],
                     "plan_calls": ["release", "target", "prepare"]},
        "premature_receipts": premature,
        "scenarios": {case["key"]: {**records[case["key"]], "changed_input": case["modified"],
                                    "calls": case["calls"]} for case in cases},
    }
    write_table(output / "transitions.csv", TRANSITION_FIELDS, records.values())
    write_table(output / "orders.csv", ORDER_FIELDS, (row for case in cases for row in order_rows(case, screen)))
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                         encoding="utf-8")
    (output / "section.md").write_text(section(records, premature, relative_bp, screen.money), encoding="utf-8")
    (output / "demo.html").write_text(screen.render(cases), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.repo, args.output)
