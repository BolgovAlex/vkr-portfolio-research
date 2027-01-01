"""Авторский расчет исполнений на заданных ориентирах TEST"""

import json
from pathlib import Path
import sys


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import feed
from app import money


def _execution(book, packet, variant):
    execution = feed.fills(packet, variant)
    if execution is None:
        return dict(status="SKIP")
    sold, bought = execution
    quantities = tuple(q - sell + buy for q, sell, buy in zip(book.qty, sold, bought, strict=True))
    actual = feed.order(book, quantities)
    if (actual.buy, actual.sell) != (bought, sold) or actual.free < 0:
        raise ValueError("STOP сверка исполнения")
    fee, slip = packet.fee - actual.fee, packet.slip - actual.slip
    difference = actual.nav - packet.nav
    if difference != fee + slip:
        raise ValueError("STOP сверка стоимости")
    return dict(
        status="RELEASE" if sold == packet.sell else "WAIT", sold=sold, bought=bought, qty=quantities,
        sell_left=tuple(p - n for p, n in zip(packet.sell, sold, strict=True)),
        buy_left=tuple(p - n for p, n in zip(packet.buy, bought, strict=True)),
        debit=actual.debit, credit=actual.credit, free=actual.free, fee=actual.fee,
        slip=actual.slip, nav_after=actual.nav, limits_ok=actual.ok,
        difference=dict(nav=difference, fee=fee, slip=slip),
    )


def diagnostics(book):
    packet = feed.reference(book)
    if packet is None:
        return dict(status="EMPTY", reference=None, variants={})
    return dict(
        status="REFERENCE", initial_qty=book.qty, initial_cash=book.cash, initial_nav=book.nav,
        reference=dict(q=packet.q, buy=packet.buy, sell=packet.sell, turn=packet.turn),
        variants={variant: _execution(book, packet, variant) for variant in feed.VARIANTS},
    )


def section(report):
    result = report["result"]
    lines = [
        "# Заявка и исполнение при переносе учебного счета",
        "",
        "На шести вымышленных счетах TEST используем общий финансово допустимый ориентир "
        "feed.reference. Это ориентир для проверки учета. Решения Келли и Марковица "
        "в рабочем интерфейсе строятся отдельными функциями на состоянии текущего сигнала",
        "",
        "Покупки оплачиваются только из свободных денег. При неполном подтверждении "
        "продаж все покупки блокируются, фактически проданные акции списываются. "
        "Оценка остатка по прежним ценам равна входящему NAV за вычетом комиссии и "
        "потери от неблагоприятной цены. Поэтому разница стоимости между частичным и "
        "полным исполнением равна разнице этих двух затрат",
        "",
        "| Счет | Вариант | Статус ориентира | Продано | Куплено | Осталось продать | Осталось купить | Разница NAV по прежним отметкам |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, row in result.items():
        if row["status"] != "REFERENCE":
            lines.append(f"| {name} | - | {row['status']} | - | - | - | - | - |")
            continue
        for variant, actual in row["variants"].items():
            if actual["status"] == "SKIP":
                lines.append(f"| {name} | {variant} | SKIP | - | - | - | - | - |")
            else:
                totals = " | ".join(str(sum(actual[key])) for key in ("sold", "bought", "sell_left", "buy_left"))
                lines.append(f"| {name} | {variant} | {actual['status']} | {totals} | "
                             f"{money(actual['difference']['nav'])} |")

    rotate = result.get("rotate", {})
    partial = rotate.get("variants", {}).get("short_sale")
    if partial is not None and partial["status"] == "WAIT":
        costs = partial["difference"]
        lines.extend([
            "",
            f"У rotate неподтверждена одна продажа, осталось купить {sum(partial['buy_left'])} акций. "
            f"Стоимость по прежним отметкам выше полного исполнения на {money(costs['nav'])}. "
            f"Удержано меньше комиссии на {money(costs['fee'])}, потери от цены ниже на {money(costs['slip'])}",
            "",
            "Если провести заявки как сделки, в учете появятся лишние покупки, исчезнет "
            "непроданная позиция и изменится доступная касса. "
            "Следующее решение должно использовать фактический состав и только зачисленные деньги",
        ])
    delayed = result.get("delayed", {})
    if rotate.get("status") == delayed.get("status") == "REFERENCE" and rotate["initial_nav"] == delayed["initial_nav"]:
        buy_rotate = sum(rotate["variants"]["full"]["bought"])
        buy_delayed = sum(delayed["variants"]["full"]["bought"])
        if buy_rotate > buy_delayed:
            lines.extend([
                "",
                f"Входящий NAV у rotate и delayed одинаков. В полном пакете rotate покупается "
                f"{buy_rotate} акций, в delayed - {buy_delayed}. Разница свободной кассы "
                f"составляет {money(rotate['initial_cash'] - delayed['initial_cash'])}, "
                "эта сумма в delayed еще ожидает расчета",
            ])
    lines.extend([
        "",
        "Программа передает на второй сигнал поступившие суммы и новые требования отдельно. "
        "Цены и доходности TEST предназначены для проверки процедуры. Фактическое рыночное "
        "исполнение и годовой риск остаются UNKNOWN",
    ])
    return "\n".join(lines) + "\n"


def main(root, out):
    if Path(feed.__file__).resolve().parents[3] != root.resolve():
        raise ValueError("STOP путь к копии")
    out.mkdir()
    result = {}
    for book in feed.cases():
        try:
            result[book.name] = diagnostics(book)
        except (ArithmeticError, KeyError, TypeError, ValueError):
            result[book.name] = dict(status="STOP", reason="Нарушена сверка учебного счета")
    status = "STOP" if any(value["status"] == "STOP" for value in result.values()) else "OK"
    report = dict(status=status, result=result)
    (out / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                    encoding="utf-8")
    (out / "section.md").write_text(section(report), encoding="utf-8")
    print(status)
    return int(status != "OK")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT OUT")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
