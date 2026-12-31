"""Открытые счетчики условного допуска по заданным срезам"""

from collections import Counter
import csv
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import feed, plan
from manage import evaluate_document, read_document


SOURCES = ("UNKNOWN", "FULL", "PARTIAL")
TYPES = ("BUY_ONLY", "SELL_ONLY", "MIXED", "HOLD", "BLOCK", "UNKNOWN")
PAIR_TYPES = ("both", "only_K", "only_J", "neither")


def _category(result):
    status = result["status"]
    if status != "CONDITIONAL":
        return status
    signed = [q for q in result["signed"] if q is not None]
    buy = any(q > 0 for q in signed)
    sell = any(q < 0 for q in signed)
    if buy and sell:
        return "MIXED"
    return "BUY_ONLY" if buy else "SELL_ONLY"


def measure(row, arm):
    """Проверить допуск и вернуть категорию без сохранения количеств"""
    result = plan(row, arm, feed.PRIMARY)
    n = row["plans"][arm]["n"]
    scores = feed.scores(row, n, feed.PRIMARY)
    valid = min(scores.values()) >= 0
    if valid:
        signed = feed.signed(row, n)
        expected = "CONDITIONAL" if any(q for q in signed if q is not None) else "HOLD"
        if result["status"] != expected or result["signed"] != signed:
            raise ValueError("Сверка условного допуска")
    elif result != {"status": "BLOCK", "signed": None}:
        raise ValueError("Заявки при отрицательном запасе")
    return _category(result)


def _group():
    return Counter(), set()


def _record(counter, dates):
    states = counter.total()
    actions = sum(counter[k] for k in TYPES[:3])
    return dict(states=states, conditional=actions, distinct_action_months=len(dates),
                conditional_pct=round(100 * actions / states, 6) if states else None,
                decision={key: counter[key] for key in TYPES})


def summarize(rows):
    books = (*feed.BOOKS, "ALL")
    stats = {b: {a: {s: _group() for s in SOURCES} for a in feed.ARMS} for b in books}
    pairs = {b: _group() for b in books}
    calendars = {b: [] for b in feed.BOOKS}
    for row in rows:
        book, day = row["book"], row["day"]
        calendars[book].append(day)
        origins = {a: row["plans"][a]["status"] for a in feed.ARMS}
        choices = {a: measure(row, a) for a in feed.ARMS}
        for b in (book, "ALL"):
            for arm, source in origins.items():
                counter, dates = stats[b][arm][source]
                category = choices[arm]
                counter[category] += 1
                if category in TYPES[:3]:
                    dates.add(day)
            if set(origins.values()) == {"UNKNOWN"}:
                counter, dates = pairs[b]
                k, j = (choices[arm] in TYPES[:3] for arm in ("K", "J"))
                counter["both" if k and j else "only_K" if k else "only_J" if j else "neither"] += 1
                dates.add(day)
    if any(calendar != list(feed.DAYS) for calendar in calendars.values()):
        raise ValueError("Границы календаря")
    totals = {b: {a: {s: _record(*item) for s, item in origins.items()} for a, origins in plans.items()}
              for b, plans in stats.items()}
    paired = {b: dict(states=counts.total(), distinct_months=len(days),
                      **{key: counts[key] for key in PAIR_TYPES})
              for b, (counts, days) in pairs.items()}
    return dict(status="OK", signal_months=len(feed.DAYS), books=totals, paired_unknown=paired,
                actual_execution="UNKNOWN", annual_var="UNKNOWN")


def _pct(number):
    return "UNKNOWN" if number is None else f"{number:.2f}".replace(".", ",")


def section(result):
    title = "# Допуск по известной части портфеля"
    if result["status"] != "OK":
        return f"{title}\n\n**{result['status']}** - {result['reason']}\n"

    text = [
        title,
        "",
        "На 106 сигналах США с августа 2010 по май 2019 года проверены готовые целые "
        "пакеты K и J трех книг. Исходная классификация R150 сохраняется. В основной группе "
        "UNKNOWN замороженная часть остается в капитале и ограничениях, а операции по ней "
        "исключены. Ее стоимостные оценки меняются независимо в пределах ±10% от опорной "
        "стоимости. Доступная касса и стоимость прежних годовых обязательств фиксированы. "
        "Минимум для сегодняшнего годового старта меняется с оценкой капитала",
        "",
        "| Книга | Вариант | Исходный статус | Состояний | Только покупка | Только продажа | Оба вида | HOLD | BLOCK | UNKNOWN | Ненулевых, % |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book, arms in result["books"].items():
        for arm, sources in arms.items():
            for source, item in sources.items():
                c = item["decision"]
                text.append(f"| {book} | {arm} | {source} | {item['states']} | {c['BUY_ONLY']} | {c['SELL_ONLY']} | "
                            f"{c['MIXED']} | {c['HOLD']} | {c['BLOCK']} | {c['UNKNOWN']} | {_pct(item['conditional_pct'])} |")
    text.extend([
        "",
        "| Книга | Состояний UNKNOWN | Разных месяцев в знаменателе | Оба | Только K | Только J | Ни один |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for book, row in result["paired_unknown"].items():
        text.append(f"| {book} | {row['states']} | {row['distinct_months']} | {row['both']} | "
                    f"{row['only_K']} | {row['only_J']} | {row['neither']} |")
    k, j = (result["books"]["ALL"][arm]["UNKNOWN"] for arm in ("K", "J"))
    text.extend([
        "",
        f"В основной группе команда допускает ненулевой учебный пакет K в {k['conditional']} "
        f"из {k['states']} состояний на {k['distinct_action_months']} разных месяцах. "
        f"Для J соответствующие числа равны {j['conditional']} из {j['states']} и "
        f"{j['distinct_action_months']} месяцев. HOLD означает допустимое отсутствие "
        "известных заявок. BLOCK означает отрицательный минимум хотя бы одного из шести запасов",
    ])
    pair = result["paired_unknown"]["ALL"]
    if all(result["books"][book]["K"]["UNKNOWN"]["conditional"] > 0 for book in feed.BOOKS):
        text.extend([
            "",
            f"У K найден ненулевой пакет на каждом из трех счетов. Из {pair['states']} "
            f"исходных UNKNOWN в {pair['only_K']} случаях проходит только K, "
            f"в {pair['only_J']} - только J, в {pair['neither']} не проходит ни один. "
            f"У K доля условных действий равна {_pct(k['conditional_pct'])}%, "
            f"у J - {_pct(j['conditional_pct'])}%",
        ])
    text.extend([
        "",
        "В вымышленном примере допущена покупка четырех известных акций при диапазоне "
        "опорного капитала от 993 до 1 007 USD. Замороженная позиция и подтвержденный "
        "нулевой остаток с неизвестной ценой остаются без заявок. Во втором вымышленном "
        "примере верхняя оценка крупной замороженной позиции при нижней оценке другой "
        "дает недостачу 0,444 USD по лимиту выпуска. Команда возвращает BLOCK и пустое "
        "поле подписанных количеств",
        "",
        "Допуск относится к заданному интервалу оценок, подтвержденным выходам, зачислению "
        "к следующей оценке и возможности последующей ликвидации. Фактическая цена, "
        "подача заявок и годовой VaR остаются UNKNOWN",
    ])
    return "\n".join(text) + "\n"


def _dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write(out, result, examples):
    _dump(out / "summary.json", result)
    (out / "section.md").write_text(section(result), encoding="utf-8")
    for name, value in examples.items():
        _dump(out / f"example_{name}.json", value)
    if result["status"] != "OK":
        return
    records = []
    for book, arms in result["books"].items():
        for arm, sources in arms.items():
            for source, item in sources.items():
                record = dict(book=book, arm=arm, source=source,
                              **{k: v for k, v in item.items() if k != "decision"}, **item["decision"])
                records.append({k: "UNKNOWN" if v is None else v for k, v in record.items()})
    with (out / "coverage.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def main(root, out, data):
    if Path(feed.__file__).resolve().parents[3] != root.resolve():
        raise ValueError("Путь к копии")
    out.mkdir()
    folder = Path(__file__).resolve().parent / "examples"
    examples = {name: evaluate_document(read_document(folder / f"{name}.json"))
                for name in ("conditional", "blocked")}
    try:
        result = summarize(feed.walk(data))
    except FileNotFoundError:
        result = dict(status="UNKNOWN", reason="Недоступен закрепленный вход")
    except (ArithmeticError, KeyError, TypeError, ValueError, StopIteration, RuntimeError):
        result = dict(status="STOP", reason="Нарушена структура, доступ или сверка допусков")
    write(out, result, examples)
    print(result["status"])
    return int(result["status"] != "OK")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py ROOT OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
