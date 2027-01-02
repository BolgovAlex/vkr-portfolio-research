"""Какие порядки трех счетов достижимы при общей переоценке выпусков"""

from pathlib import Path
from fractions import Fraction as Q
import argparse, sys, json, re


def fmt(x, n=2):
    return f"{float(Q(x)):,.{n}f}".replace(",", " ").replace(".", ",")


def percent(t):
    if not re.fullmatch(
        r"[0-9]{1,3}([.,][0-9]{1,10})?|[0-9]{1,80}/[1-9][0-9]{0,79}", t
    ):
        raise argparse.ArgumentTypeError(
            "укажите проценты числом или дробью от 0 до 100"
        )
    x = Q(t.replace(",", "."))
    if x > 100:
        raise argparse.ArgumentTypeError("сдвиг больше 100%")
    return x


def margin(z, r):
    return min(Q(b) + r * Q(k) for b, k in z["lines"])


def evaluate(c, pct):
    if pct < 0 or pct > 100:
        raise ValueError("предел")
    x = Q(pct) / 100
    out = dict(
        date=c["id"],
        phase=c["phase"],
        stress_pct=str(pct),
        source="R67",
        orders={},
        pairs={},
    )
    for key, v in c["orders"].items():
        gap = margin(v, x)
        out["orders"][key] = dict(
            rho_bp=v["rho_bp"],
            margin_usd=str(gap),
            result="STRICT" if gap > 0 else "TIE" if gap == 0 else "IMPOSSIBLE",
        )
    for p, r in c["pairs"].items():
        b = Q(r["gap_usd"])
        h = x * Q(r["norm_usd"])
        out["pairs"][p] = dict(
            low_usd=str(b - h),
            high_usd=str(b + h),
            rho_bp=r["rho_bp"],
            excess_bp=r["excess_bp"],
        )
    if "comparison" in c:
        out["r133_2020_excess_bp"] = c["comparison"]
    return out


def describe(v):
    lines = [
        f"США   {v['date']}   {v['phase']}   Предел изменения одной цены ±{fmt(v['stress_pct'], 10).rstrip('0').rstrip(',')}%",
        "H - исторический Келли, B - Келли с бустингом, M - Марковиц",
        "Одна цена выпуска для всех счетов. Количество акций, касса и права фиксированы",
        "",
        "Пара       Минимум, USD   Максимум, USD   Порог равенства",
    ]
    for k, z in v["pairs"].items():
        limit = (
            fmt(Q(z["rho_bp"]) / 100, 4) + "%"
            if z["rho_bp"] is not None
            else "выше 100%"
        )
        lines.append(
            f"{k} {fmt(z['low_usd']):>18} {fmt(z['high_usd']):>15} {limit:>18}"
        )
    lines += ["", "При одном наборе цен, слева больший капитал"]
    for state, desc in [
        ("STRICT", "Строго"),
        ("TIE", "Только с равенством"),
        ("IMPOSSIBLE", "Недостижимо"),
    ]:
        names = [key for key, order in v["orders"].items() if order["result"] == state]
        if names:
            lines.append(desc + "   " + ", ".join(names))
    if "r133_2020_excess_bp" in v:
        lines += [
            "",
            "Эффект B-M за 2020 год до переоценки по отношению множителей",
            "Целые акции по 30.12   " + fmt(v["pairs"]["B-M"]["excess_bp"]) + " б.п.",
            "Доли по 31.12 с условной предысторией   "
            + fmt(v["r133_2020_excess_bp"]["B-M"])
            + " б.п.",
        ]
    lines += [
        "Пороги в таблице округлены. Классификация точная. Это сценарий оценки, без новых сделок"
    ]
    return "\n".join(lines)


def main(args=None):
    p = argparse.ArgumentParser(description=__doc__, prog="vkr.py closing")
    p.add_argument("--date", default="2020-12-30", help="дата снимка ГГГГ-ММ-ДД")
    p.add_argument(
        "--stress",
        default=Q(5),
        type=percent,
        help="максимальный сдвиг одной цены в процентах, в том числе дробью",
    )
    p.add_argument("--json", action="store_true", help="точные значения в виде дробей")
    a = p.parse_args(args)
    try:
        cases = json.loads((Path(__file__).parent / "output/data.json").read_bytes())[
            "cases"
        ]
        if a.date not in cases:
            print("Доступные даты - " + ", ".join(cases), file=sys.stderr)
            return 2
        v = evaluate(cases[a.date], a.stress)
        print(json.dumps(v, ensure_ascii=False, indent=2) if a.json else describe(v))
    except (OSError, ValueError, TypeError, KeyError, ZeroDivisionError):
        print("STOP - проверьте файлы R216", file=sys.stderr)
        return 2
    return 0
