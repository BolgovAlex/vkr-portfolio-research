"""R202. Сначала приход заявки, затем отдельная оценка через полчаса"""

from fractions import Fraction as Q
import argparse, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r202 import feed
from r202.feed import require
from r202.results.astra.api import envelope
from r202.results.sol_1.api import compare
from r202.results.sol_2.api import statement, render
from r202.results.sol_3.api import threshold
from r202.results.sol_4.api import depth


def on_arrival(c):
    require(
        c["arrival_ns"] == c["signal_ns"] + 10**6 * c["delay_ms"]
        and c["delay_ms"] in feed.DELAYS,
        "время",
    )
    limit = threshold(c)
    require(limit["status"] == feed.PASS, "порог не установлен", feed.UNKNOWN)
    return {k: limit[k] for k in ("sure_through", "possible_through")}


def budget(limits, move):
    sure, possible = (limits[k] for k in ("sure_through", "possible_through"))
    if sure == "INF" or move <= Q(sure):
        return feed.PASS
    if possible != "INF" and move > Q(possible):
        return feed.FAIL
    return feed.UNKNOWN


def posted(c, witness, m1, rate):
    q, g = witness["q"], witness["gross"]
    ledger = statement(c, q, g, m1)
    cash = ledger["cash"]
    debit = Q(cash["purchase_debit_cents"])
    due = Q(cash["sale_receivable_cents"])
    fee = Q(ledger["fee_cents"])
    require(
        (debit, due) == ((g + fee, 0) if c["d"] == 1 else (0, g - fee))
        and Q(cash["spendable_delta_cents"]) == -debit,
        "деньги",
    )
    require(
        Q(ledger["total_bp"]) == Q(rate)
        and Q(ledger["total_cents"])
        == debit
        - due
        + c["d"] * Q((c["shares"] - q) * m1 - c["shares"] * c["mid2"], 2),
        "переоценка",
    )
    return ledger


def evaluate(c, limits, m1):
    row = {
        k: c[k]
        for k in (
            "id",
            "signal_id",
            "symbol",
            "side",
            "shares",
            "delay_ms",
            "mid2",
            "safe",
            "q0",
            "lo",
            "visible_hi",
            "amount_lo_micros",
            "amount_hi_micros",
            "hi",
        )
    }
    row.update(limits, next_mid2=m1, panel="NO_MARK" if m1 is None else "PAIRED")
    require((m1 is None) == (c["signal_ns"] == 55800 * 10**9), "пропуск отметки")
    if m1 is None:
        return row, []
    a = envelope(c, m1)
    b = compare(c, m1)
    d = depth(c, m1)
    move = c["d"] * Q(m1 - c["mid2"], 2)
    require(
        a["status"] == b["status"] == d["status"] == budget(limits, move),
        "не совпал порог",
    )
    for k in ("lo_bp", "hi_bp"):
        require(Q(a[k]) == Q(b["safe_" + k]) == Q(d[k]), "граница потери")
    row.update(
        move_cents=str(move),
        base_bp=b["base_bp"],
        base_status=b["base_status"],
        visible_status=d["visible_status"],
        order=b["order"],
        status=a["status"],
        lo_bp=a["lo_bp"],
        hi_bp=a["hi_bp"],
        interior=any(a[k] != a["endpoint_" + k] for k in ("lo_bp", "hi_bp")),
    )
    ledgers = []
    for p, w in (("lo", "min_at"), ("hi", "max_at")):
        data = posted(c, a[w], m1, a[p + "_bp"])
        ledgers.append(data)
        row.update(
            {
                p + "_" + k: data[k]
                for k in (
                    "filled",
                    "gross_cents",
                    "fee_cents",
                    "price_cents",
                    "opportunity_cents",
                    "total_cents",
                )
            }
        )
    return row, ledgers


def panel():
    cases = list(feed.cases())
    limits = [on_arrival(c) for c in cases]
    marks = feed.marks()
    for c, t in zip(cases, limits):
        yield evaluate(c, t, marks[c["signal_id"]])[0]


def display(value):
    return (
        "без ограничения"
        if value == "INF"
        else f"{float(Q(value)):.5f}".replace(".", ",")
    )


def movement(c, cents):
    if cents == "INF":
        return "без ограничения"
    return f"{display(Q(cents) * 200 / c['mid2'])}% ({display(cents)} цента на акцию)"


def settlement(c):
    def usd(x):
        return f"{x // 1000000:,}".replace(",", " ") + f",{x % 1000000:06d}"

    lo, hi = c["amount_lo_micros"], c["amount_hi_micros"]
    label = "Списание" if c["d"] == 1 else "Требование к расчету"
    value = usd(lo) if lo == hi else f"{usd(lo)} .. {usd(hi)}"
    return f"{label} с учетом комиссии, USD    {value}"


def inspect(key, later):
    c = next((x for x in feed.cases() if x["id"] == key), None)
    require(c is not None, "неизвестный срез")
    limits = on_arrival(c)
    sign = "рост" if c["d"] == 1 else "снижение"
    lines = [
        f"Nasdaq 21.06.2012 | {key} | условный расчет",
        f"Лимит {c['safe'] / 100:.2f} USD, возможно от {c['lo']} до {c['hi']} акций из {c['shares']}".replace(
            ".", ","
        ),
        settlement(c),
        f"После прихода | неблагоприятное движение - {sign} середины от момента сигнала",
        f"Порог для всех исходов    {movement(c, limits['sure_through'])}",
        f"Порог хотя бы для одного    {movement(c, limits['possible_through'])}",
    ]
    if later:
        row, ledgers = evaluate(c, limits, feed.marks()[c["signal_id"]])
        if not ledgers:
            lines.append("NO_MARK - следующий срез отсутствует")
        else:
            lines.extend(
                [
                    f"Через полчаса | движение со знаком    {movement(c, row['move_cents'])}",
                    f"Потеря на весь заказ, б.п.    {display(row['lo_bp'])} .. {display(row['hi_bp'])}    {row['status']}",
                    f"По лучшей встречной цене сигнала, б.п.    {display(row['base_bp'])}",
                ]
            )
            for name, ledger in zip(
                ("Минимальная потеря", "Максимальная потеря"), ledgers
            ):
                lines.extend(["", name, render(ledger)])
                if row["lo_bp"] == row["hi_bp"]:
                    break
            lines.append("Оценка остатка не меняет деньги на счете")
    return "\n".join(lines)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("key")
    cli.add_argument(
        "--later", action="store_true", help="добавить переоценку через полчаса"
    )
    args = cli.parse_args()
    try:
        print(inspect(args.key, args.later))
    except (ValueError, TypeError, OSError, KeyError) as err:
        raise SystemExit("STOP - проверьте ключ и целостность входов") from None
