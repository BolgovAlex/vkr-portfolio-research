"""Повтор условного сравнения стаканов по закрепленным входам"""

import argparse
import csv
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapter import CALENDAR, CALENDAR_SHA256, DEPTHS, MODELS, analyze, exact, ladder
from static_book import depth_svg, static_books


BASE = "a078041f809e97ed50f547a9735e13ae5aefe3a3"
CYCLE = "research/hq_reviews/r62"
FIXED = f"{CYCLE}/fixed"
KIT = f"{CYCLE}/kit.sha256"
KIT_SHA256 = "4fb91ac699870e5347197ca24092cf96ee6fbf96a92e0f0c1500527629cc67a7"
LIMITS = "research/hq_reviews/r61/results/sol_4/output/limit_distances.csv"
PANEL_END = "2020-03-31"


def verified(repo, relative, digest):
    try:
        payload = (repo / relative).read_bytes()
    except OSError as error:
        raise FileNotFoundError(relative) from error
    if sha256(payload).hexdigest() != digest:
        raise ValueError(f"{relative}/PINNED_HASH_MISMATCH")
    return payload


def pinned_inputs(repo):
    kit = verified(repo, KIT, KIT_SHA256)
    pins = {path: digest for digest, path in (line.split(maxsplit=1) for line in kit.decode().splitlines())}
    sources = [{"path": KIT, "sha256": KIT_SHA256}]
    data = {}
    for relative in (f"{FIXED}/daily.csv", f"{FIXED}/orders.csv", LIMITS):
        if relative not in pins:
            raise ValueError(f"{relative}/MISSING_PIN")
        digest = pins[relative]
        data[relative] = verified(repo, relative, digest)
        sources.append({"path": relative, "sha256": digest})
    verified(repo, CALENDAR, CALENDAR_SHA256)
    sources.append({"path": CALENDAR, "sha256": CALENDAR_SHA256})
    return sources, list(csv.DictReader(data[LIMITS].decode().splitlines()))


def illustration():
    evidence = []
    for limit in (10002, 10003):
        row = ladder.walk("buy", 100, 10000, limit, 25)
        evidence.append({
            "case": "SYNTHETIC_TIGHTER_LIMIT" if limit == 10002 else "SYNTHETIC_WIDER_LIMIT",
            "requested_shares": 100, "close_cents": 10000, "limit_cents": limit, "first_level_shares": 25,
            "filled_shares": row["filled"], "unfilled_shares": row["unfilled"],
            "vwap_cents": exact(row["vwap_cents"]),
            "mean_close_loss_cents_per_filled_share": exact(Fraction(row["close_loss_cents"], row["filled"])),
            "fee_micro": row["fee_micro"], "reason": row["reason"],
        })
    return evidence


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def write_table(path, rows):
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8") as target:
        writer = csv.DictWriter(target, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def display(value, places):
    rational = Fraction(value)
    number = Decimal(rational.numerator) / Decimal(rational.denominator)
    return f"{number:.{places}f}".replace(".", ",")


def manuscript(quarter, annual, control):
    totals = {(row["model"], row["side"], row["first_level_base_shares"]): row
              for row in quarter["rows"]["book_totals.csv"] if row["scope"] == "PERIOD"}
    table = []
    for model in MODELS:
        for depth in DEPTHS:
            buy, sell = (totals[model, side, depth] for side in ("buy", "sell"))
            buy_shares = f'{buy["filled"]} / {buy["submitted_shares"]}'
            sell_shares = f'{sell["filled"]} / {sell["submitted_shares"]}'
            buy_cost = display(Fraction(buy["all_in_cost_micro"], 1_000_000), 2)
            sell_cost = display(Fraction(sell["all_in_cost_micro"], 1_000_000), 2)
            table.append(f"| {model} | {depth} | {buy_shares} | {sell_shares} | {buy_cost} | {sell_cost} |")
    table = "\n".join(table)
    by_pair = {(row["pair"], row["side"], row["first_level_base_shares"]): row
               for row in quarter["rows"]["pair_totals.csv"] if row["scope"] == "PERIOD"}
    b, h = totals["B", "buy", 25], totals["H", "buy", 25]
    price_b, price_h = (display(row["mean_close_loss_cents_per_filled_share"], 3) for row in (b, h))
    rate_b, rate_h = (display(Fraction(row["filled"] * 100, row["submitted_shares"]), 1) for row in (b, h))
    shallow, deep = (by_pair["B-H", "buy", d] for d in (5, 25))
    shallow_cost, deep_cost = (display(Fraction(row["delta_all_in_cost_micro"], 1_000_000), 2)
                               for row in (shallow, deep))
    orders = quarter["rows"]["order_book.csv"]
    partial = sum(row["first_level_base_shares"] == 5 and 0 < row["filled"] < row["submitted_shares"] for row in orders)
    fe = next(row for row in orders if (row["model"], row["date"], row["security_id"], row["side"],
              row["first_level_base_shares"]) == ("H", "2020-03-02", "CUSIP.337932107", "sell", 5))
    boundary = fe["minimum_first_level_shares_for_full_le_2c"]
    plan = annual["summary"]
    peg = plan["example"]
    return f"""## Чувствительность исполнения к доступной глубине

Для 105 поданных заявок трех портфелей за первый квартал 2020 года построен условный пятиуровневый стакан. B - Келли с бустингом, H - Келли с историей, M - календарный Марковиц. Цены для покупок на 1-5 центов выше условного закрытия, для продаж на столько же ниже. При первом уровне d последующие уровни содержат 2d, 3d, 4d и 5d акций. Каждый портфель получает один и тот же начальный стакан на выпуск и дату; его объем расходуется только внутри данной книги. Денежная потеря в таблице складывается из отклонения от условного закрытия на исполненных акциях и комиссии 3 б.п. от их номинала

| Книга | d, акций | Куплено / подано, акций | Продано / подано, акций | Потеря покупки, USD | Потеря продажи, USD |
| --- | ---: | ---: | ---: | ---: | ---: |
{table}

В каждом сценарии {quarter['summary']['archived_zero_fill_orders']} исходных лимитов отклоняют заявку еще на цене закрытия. При d = 5 дополнительно {partial} заявки исполнены частично из-за исчерпания пяти уровней. При d = 25 и 100 весь прошедший исходный лимит объем помещается в стакан. На покупках B и H по d = 25 средняя потеря на исполненной акции составляет {price_b} и {price_h} цента, доли исполнения по числу поданных акций - {rate_b}% и {rate_h}% соответственно. Денежная разность B минус H меняет знак с {shallow_cost} USD при d = 5 на {deep_cost} USD при d = 25. Объем B в обоих случаях меньше объема H на {abs(shallow['delta_filled'])} и {abs(deep['delta_filled'])} акций. Сравнение денег относится к исполненной части; для остатка нужна собственная наблюдаемая или сценарная стоимость

При продаже {fe['submitted_shares']} акций FE 2 марта стакан с d = 5 заполняет {fe['filled']} акций и оставляет {fe['unfilled']}. Из {display(Fraction(fe['close_loss_cents'], 100), 2)} USD отклонения от закрытия {display(Fraction(fe['first_level_cents'], 100), 2)} USD приходится на первый цент до лучшей цены, {display(Fraction(fe['best_loss_cents'], 100), 2)} USD - на переход к более дальним уровням. При неизменных уровнях со второго минимальный первый уровень для полного исполнения с потерей не выше 2 центов на акцию равен {boundary} акциям: средняя потеря {fe['minimum_depth_loss_cents_per_share']} цента. При глубине {boundary - 1} акций исполнение все еще полное, но средняя потеря уже {fe['one_share_less_mean_loss_cents']} цента. В расчете вся заявка сначала получает бюджет одного цента на акцию, затем дополнительные центы расходуются на самые дешевые допустимые уровни. Каждая замена дальней акции первой сохраняет исполнение и экономит ее добавочную стоимость, поэтому это точная целочисленная граница

В отдельном искусственном примере ужесточение лимита на один цент снижает среднюю потерю с {control[1]['mean_close_loss_cents_per_filled_share']} до {control[0]['mean_close_loss_cents_per_filled_share']} цента, одновременно оставляя {control[0]['unfilled_shares']} акций из 100 без исполнения. Цена полного отказа и VWAP для него не определены. Для стандартного размера 100 акций на 12 датах измерение дало {plan['known_keys']} известных ключей из {plan['keys']}. Для целочисленных цен условие покупки по исходной дробной границе совпадает с условием по ее округлению вниз; для продаж действует округление вверх. На заданной сетке вместимость, исполненный объем и VWAP совпали для обеих границ. У PEG 1 апреля при d = 5 доступны {peg['filled_shares']} акций по средней цене {display(peg['vwap_cents'], 2)} цента при лимите {peg['rounded_limit_cents']} центов; остаются {peg['residual_shares']} акций, хотя все пять уровней выше лимита. [Ступени глубины PEG](figure.svg)

Эти величины характеризуют условную реакцию фиксированных заявок на глубину и предел цены. Квартальные права, состав портфелей и последующая история счета в такой проверке не пересчитываются. На аукционе реальное распределение, объем в очереди и измеренное проскальзывание остаются неизвестными
"""


def run(repo, out):
    out.mkdir(parents=True, exist_ok=True)
    operational = {
        "base_sha": BASE, "annual_slots": "NOT_GRANTED", "annual_slot_count": 72,
        "strict_march_transition": "STOP", "real_execution": "UNKNOWN", "observed_depth": "UNKNOWN",
    }
    try:
        sources, limits = pinned_inputs(repo)
    except (FileNotFoundError, ValueError) as error:
        status = "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP"
        write_json(out / "status.json", {**operational, "status": status, "issues": [{"key": "pins", "reason": str(error)}]})
        return 2
    quarter = analyze(repo / FIXED, PANEL_END)
    annual = static_books(limits)
    ready = quarter["status"] == "OK" and annual["status"] != "STOP" and annual["summary"].get("example")
    status = "STOP" if "STOP" in (quarter["status"], annual["status"]) else (
        "UNKNOWN" if "UNKNOWN" in (quarter["status"], annual["status"]) else "OK"
    )
    write_json(out / "status.json", {
        **operational, "status": status, "quarter_status": quarter["status"], "quarter_end": quarter["end"],
        "quarter_issues": quarter["issues"], "annual_static_status": annual["status"], "annual_static_issues": annual["issues"],
        "quarter_summary": quarter["summary"], "annual_static_summary": annual["summary"],
    })
    for name, rows in {**quarter["rows"], **annual["rows"], "input_versions.csv": sources}.items():
        write_table(out / name, rows)
    if not ready:
        return 2
    control = illustration()
    write_table(out / "one_cent_example.csv", control)
    (out / "figure.svg").write_text(depth_svg(annual), encoding="utf-8")
    (out / "section.md").write_text(manuscript(quarter, annual, control), encoding="utf-8")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    return run(args.repo, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
