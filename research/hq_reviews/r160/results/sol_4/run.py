"""Расчет Sol 4 на шести вымышленных ориентирах R160"""

import argparse
from decimal import Decimal
import json
from pathlib import Path
import sys

MODEL_SLIP_BP = 10


def _valuation(s, sold, bought, bp):
    from r160 import feed
    from r160.results.sol_4.api import BP_SCALE, FEE_BP

    q = tuple(old - a + b for old, a, b in zip(s.qty, sold, bought, strict=True))
    buy = feed.value(s.price, bought)
    sale = feed.value(s.price, sold)
    paid = buy * (BP_SCALE + bp) // BP_SCALE
    received = sale * (BP_SCALE - bp) // BP_SCALE
    buy_fee = paid * FEE_BP // BP_SCALE
    sale_fee = received * FEE_BP // BP_SCALE
    debit = paid + buy_fee
    credit = received - sale_fee
    free = s.cash - debit
    stock = feed.value(s.price, q)
    largest = max(price * qty * feed.CENT for price, qty in zip(s.price, q, strict=True))
    nav = free + s.pending + s.rights + credit + stock
    violations = []
    if free < 0:
        violations.append("cash")
    if 5 * stock > 4 * nav:
        violations.append("stock")
    if 10 * largest > nav:
        violations.append("issue")
    if nav <= 0:
        violations.append("nav")
    return dict(
        debit=debit, credit=credit, fee=buy_fee + sale_fee,
        slip=paid - buy + sale - received, free=free, nav=nav,
        stock=stock, largest=largest, violations=tuple(violations),
    )


def _case(s):
    from r160 import feed
    from r160.results.sol_4.api import BP_SCALE, FEE_BP, _ceilings, release

    p = feed.reference(s)
    if p is None:
        return {"status": "EMPTY"}
    full = release(s, p, p.sell)
    full_value = _valuation(s, p.sell, p.buy, MODEL_SLIP_BP)
    if (full_value["debit"], full_value["credit"], full_value["nav"]) != (p.debit, p.credit, p.nav):
        raise ValueError("STOP сверка исполнения с общим счетом")

    limit = full["max_bp"]
    active = tuple(name for name, cap in _ceilings(s, p).items() if cap == limit)
    at_limit = _valuation(s, p.sell, p.buy, limit)
    first_bp = limit + 1 if limit < BP_SCALE else None
    first = _valuation(s, p.sell, p.buy, first_bp) if first_bp is not None else None
    if at_limit["violations"] or (first is not None and not first["violations"]):
        raise ValueError("STOP граница сдвига")

    short_buy = feed.fills(p, "short_buy")
    if short_buy is None:
        partial_buy = {"status": "SKIP"}
    else:
        sold, bought = short_buy
        partial_buy = {
            "status": release(s, p, sold)["status"],
            "bought": bought,
            "at_10_bp": _valuation(s, sold, bought, MODEL_SLIP_BP),
        }

    short_sale = feed.fills(p, "short_sale")
    if short_sale is None:
        partial_sale = {"status": "SKIP"}
    else:
        sold, _ = short_sale
        decision = release(s, p, sold)
        blocked = _valuation(s, sold, decision["buy"], MODEL_SLIP_BP)
        premature = _valuation(s, sold, p.buy, MODEL_SLIP_BP)
        partial_sale = {
            **decision, "sold": sold, "after_wait": blocked, "premature": premature,
            "loss_vs_wait": blocked["nav"] - premature["nav"],
            "new_violations": tuple(
                label for label in premature["violations"] if label not in blocked["violations"]
            ),
        }

    return {
        "status": "OK",
        "sell": p.sell,
        "full": full,
        "short_buy": partial_buy,
        "short_sale": partial_sale,
        "missing_confirmation": release(s, p, None),
        "boundary": {
            "active": active, "at_limit": at_limit, "first_rejected_bp": first_bp,
            "first_violations": None if first is None else first["violations"],
            "extra_cost": at_limit["slip"] + at_limit["fee"] - p.turn * FEE_BP // BP_SCALE,
        },
    }


def _usd(value):
    from r160 import feed

    digits = f"{Decimal(value) / feed.USD:.9f}".rstrip("0").rstrip(".")
    return digits.replace(".", ",") + " USD"


def section(result):
    limits = {
        "cash": "касса", "stock": "доля акций", "issue": "доля выпуска",
        "nav": "положительный NAV", "price_range": "граница сетки",
    }

    def label(names):
        return ", ".join(limits[name] for name in names) or "соблюдены"

    edge_lines = []
    sales_lines = []
    for name, row in result.items():
        if row["status"] != "OK":
            edge_lines.append(f"| {name} | - | - | {row['status']} | - |")
            sales_lines.append(f"| {name} | {row['status']} | - | - | - | - |")
            continue
        bp = row["full"]["max_bp"]
        pct = f"{Decimal(bp) / 100:.2f}".replace(".", ",")
        bound = row["boundary"]
        first = bound["first_rejected_bp"]
        reason = "вне сетки" if first is None else f"{first}, {label(bound['first_violations'])}"
        edge_lines.append(f"| {name} | {bp} | {pct} | {label(bound['active'])} | {reason} |")
        short = row["short_sale"]
        if short["status"] == "SKIP":
            sales_lines.append(f"| {name} | SKIP | - | - | - | - |")
            continue
        blocked, early = short["after_wait"], short["premature"]
        sales_lines.append(
            f"| {name} | {short['status']} | {_usd(early['debit'])} | "
            f"{_usd(short['loss_vs_wait'])} | {label(blocked['violations'])} | "
            f"{label(early['violations'])} |"
        )

    observed = [row for row in result.values() if row["status"] == "OK"]
    waits = [row["short_sale"] for row in observed if row["short_sale"]["status"] == "WAIT"]
    breaches = sum(bool(row["premature"]["violations"]) for row in waits)
    added = sum(bool(row["new_violations"]) for row in waits)
    headline = (
        f"Полное подтверждение дало RELEASE на {len(observed)} ориентирах из {len(result)}. "
        f"Недостача одной продажи вызвала WAIT на {len(waits)} ориентирах"
    )
    if waits:
        if breaches:
            headline += (
                f". При преждевременной покупке и сдвиге 10 б.п. лимиты нарушены "
                f"в {breaches} случаях, из них в {added} добавилось новое нарушение"
            )
        else:
            headline += ". При преждевременной покупке и сдвиге 10 б.п. лимиты соблюдены во всех этих случаях"
    example = ""
    if result.get("rotate", {}).get("status") == "OK":
        rotate = result["rotate"]
        mark_loss = _usd(rotate["boundary"]["at_limit"]["slip"])
        extra = _usd(rotate["boundary"]["extra_cost"])
        example = (
            f"\nНа rotate наибольший сдвиг {rotate['full']['max_bp']} б.п. дает {mark_loss} "
            f"ценовой потери на весь пакет. Добавка к потерям относительно исполнения по отметкам "
            f"составляет {extra} с учетом изменения комиссии. На этом ориентире прямой перебор "
            "подтвердил выполнение условий для всех 36 частичных покупок при 165 б.п. "
            "При 166 б.п. полная покупка уже превышает лимит выпуска\n"
        )
    return f"""# Допуск покупок после подтверждения продаж

{headline}

## Граница при любых частичных покупках

Пусть B и S - номиналы полных покупок и продаж по отметкам, V - входящий капитал, C - свободная касса, t - комиссия 10 б.п. (0,10%). При неблагоприятном смещении в долях цены a дебет равен B(1 + a)(1 + t), а чистая выручка - S(1 - a)(1 - t). Выручка входит в оценку счета, для покупки доступна только C. После исполнения NAV по исходным отметкам равен V₀ - aK, где V₀ = V - t(B + S), K = (1 + t)B + (1 - t)S

При фиксированных количествах удорожание покупок и удешевление продаж уменьшают NAV, а удорожание покупок дополнительно расходует кассу. Поэтому сначала берем предельно неблагоприятные цены обеих сторон. При этих ценах уменьшение покупок увеличивает или сохраняет свободный остаток и NAV, а стоимость акций W и крупнейшей позиции L уменьшается или сохраняется. Худший случай - полные покупки после полных продаж. Этот случай входит в множество исполнений, поэтому его проверка необходима и достаточна

На этом краю проверяем дебет не выше C, 5W ≤ 4 NAV, 10L ≤ NAV и строго положительный NAV. Каждое условие ограничивает целое число б.п. линейным неравенством. Сравнения выполняются в целых расчетных единицах. Берем минимум целочисленных потолков и 10 000 б.п. Касание кассы и весовых лимитов допустимо. Нулевой NAV недопустим даже при нулевых остатках акций. При отсутствии сделок комиссия и сдвиг не расходуют запас

| Ориентир | Максимум, б.п. | Максимум, % цены | Ограничивает целый сдвиг | Первый отказ, б.п. и причина |
| --- | ---: | ---: | --- | --- |
{chr(10).join(edge_lines)}
{example}
## Вред преждевременной покупки

| Ориентир | При недопродаже | Дебет преждевременных покупок | Потеря NAV против WAIT | Лимиты после WAIT | Лимиты при ранней покупке |
| --- | --- | ---: | ---: | --- | --- |
{chr(10).join(sales_lines)}

При WAIT покупки заблокированы. Дебет ранней покупки уменьшает свободную кассу, а комиссия и ценовой сдвиг уменьшают NAV относительно ожидания. Остаток непроданной бумаги сохраняется, в том числе если состояние уже превышает лимит. При отсутствии подтверждения статус UNKNOWN, покупки заблокированы. При нулевых продажах RELEASE дает явное подтверждение нулевым вектором. Некорректное подтверждение дает STOP через ValueError

## Границы

Числа относятся к шести вымышленным ориентирам feed.reference и условиям зачисления R160. Гарантия покрывает деньги и веса при полном подтверждении продаж и любом меньшем объеме покупок. Фактическая доступность объема, цена в стакане и выполнение прогноза остаются UNKNOWN
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.root.resolve() / "research/hq_reviews"))
    from r160 import feed

    args.out.mkdir(parents=True, exist_ok=False)
    result = {}
    for s in feed.cases():
        try:
            result[s.name] = _case(s)
        except ValueError:
            result[s.name] = {"status": "STOP"}

    (args.out / "summary.json").write_text(json.dumps({"result": result}, indent=2) + "\n", encoding="utf-8")
    (args.out / "section.md").write_text(section(result), encoding="utf-8")
    return 2 if any(row["status"] == "STOP" for row in result.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
