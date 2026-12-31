"""Открытый охват команды по условным отметкам на сигнале"""

from collections import Counter
import csv
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import CHECKS, PERMITTED, audits, plan
from manage import evaluate_document, read_document


BOOKS = ("H", "B", "M")
ARMS = ("K", "J")
SOURCES = ("FULL", "PARTIAL", "UNKNOWN", "STOP", "INACTIVE")
OUTCOMES = ("ALLOW", "HOLD", "BLOCK", "UNKNOWN", "INACTIVE")
MONTHS = 106


def _counter():
    return dict(input=Counter(), decision=Counter(), full=Counter())


def _arm_record(stats):
    size = stats["input"].total()
    full = stats["input"]["FULL"]
    return dict(
        states=size,
        source={key: stats["input"][key] for key in SOURCES},
        decision={key: stats["decision"][key] for key in OUTCOMES},
        full_decision={key: stats["full"][key] for key in ("ALLOW", "HOLD", "BLOCK")},
        full_pct=round(100 * full / size, 6) if size else None,
        allow_pct_of_full=round(100 * stats["full"]["ALLOW"] / full, 6) if full else None,
    )


def measure(row, expected_scores):
    outcomes, sales = {}, {}
    for arm in ARMS:
        proposal = row["plans"][arm]
        source = proposal["status"]
        verdict = plan(row, arm)
        outcomes[arm] = source, verdict["status"]
        if source != "FULL":
            continue
        target = proposal["n"]
        full, worst = audits(row, target)
        if full.margins != expected_scores(row, target, short=False) or worst.margins != expected_scores(row, target):
            raise ValueError("Сверка запасов с общим входом")
        failed = [key for key in CHECKS if worst.margins[key] < 0]
        if (verdict["status"] in PERMITTED) == bool(failed) or verdict["reasons"] != failed:
            raise ValueError("Сверка допуска")
        if verdict["status"] in PERMITTED:
            signed = tuple(n - m for n, m in zip(target, row["m"], strict=True))
            if verdict["signed"] != signed or (verdict["status"] == "ALLOW") != any(signed):
                raise ValueError("Сверка целого пакета")
        elif verdict["signed"] is not None:
            raise ValueError("Заявки при отказе")
        sales[arm] = worst.sales != full.sales
    return outcomes, sales


def summarize(rows, scores):
    stats = {book: {arm: _counter() for arm in ARMS} for book in (*BOOKS, "ALL")}
    common = {book: dict(states=0, full_pairs=0, sale_pairs=0) for book in (*BOOKS, "ALL")}
    calendars = {book: [] for book in BOOKS}
    for row in rows:
        book = row["book"]
        calendars[book].append(row["day"])
        values, sales = measure(row, scores)
        for key in (book, "ALL"):
            common[key]["states"] += 1
            if len(sales) == len(ARMS):
                common[key]["full_pairs"] += 1
                common[key]["sale_pairs"] += int(any(sales.values()))
            for arm, (source, outcome) in values.items():
                sample = stats[key][arm]
                sample["input"][source] += 1
                sample["decision"][outcome] += 1
                if source == "FULL":
                    sample["full"][outcome] += 1
    if len(calendars["H"]) != MONTHS or len(set(calendars["H"])) != MONTHS or any(
        calendar != calendars["H"] for calendar in calendars.values()
    ):
        raise ValueError("Календарь срезов")
    totals = {book: {arm: _arm_record(sample) for arm, sample in variants.items()}
              for book, variants in stats.items()}
    return dict(status="OK", signal_months=MONTHS, paired_coverage=common, books=totals,
                actual_execution="UNKNOWN", annual_var="UNKNOWN")


def _pct(number):
    if number is None:
        return "UNKNOWN"
    return f"{number:.2f}".replace(".", ",")


def section(result):
    headline = "# Допуск целого учебного пакета"
    if result["status"] != "OK":
        return f"{headline}\n\n**{result['status']}** - {result['reason']}\n"
    text = [
        headline,
        "",
        "Условные позиции проверены на 106 сигналах США с августа 2010 по май 2019 года "
        "по книгам H, B и M. Целые исходные количества получены по отметкам на сигнале. "
        "Команда выдает подписанные изменения только для полного пакета, у которого все "
        "пять запасов неотрицательны при независимом недоисполнении каждой продажи "
        "текущего состава на одну акцию",
        "",
        "| Книга | Вариант | Состояний | FULL | PARTIAL | UNKNOWN | STOP | ALLOW из FULL | HOLD из FULL | BLOCK из FULL |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book, variants in result["books"].items():
        for arm, item in variants.items():
            src, full = item["source"], item["full_decision"]
            text.append(f"| {book} | {arm} | {item['states']} | {src['FULL']} | {src['PARTIAL']} | "
                        f"{src['UNKNOWN']} | {src['STOP']} | {full['ALLOW']} | {full['HOLD']} | {full['BLOCK']} |")
    text.extend([
        "",
        "| Книга | Общих состояний | Полных пар | Полных пар с продажей хотя бы в одном пакете |",
        "| --- | ---: | ---: | ---: |",
    ])
    for book, item in result["paired_coverage"].items():
        text.append(f"| {book} | {item['states']} | {item['full_pairs']} | {item['sale_pairs']} |")
    k, j = (result["books"]["ALL"][arm] for arm in ARMS)
    text.extend([
        "",
        f"У K и J полное ценовое покрытие получено в {_pct(k['full_pct'])}% и "
        f"{_pct(j['full_pct'])}% проверенных состояний. Из {k['source']['FULL']} полных "
        f"пакетов K заявки допустимы в {k['full_decision']['ALLOW']} случаях "
        f"({_pct(k['allow_pct_of_full'])}%), из {j['source']['FULL']} полных пакетов J - "
        f"в {j['full_decision']['ALLOW']} ({_pct(j['allow_pct_of_full'])}%). "
        "HOLD означает допустимый пакет с нулевым изменением. PARTIAL дает BLOCK, "
        "даже если у известной части есть запас",
        "",
        "Покупки резервируются из начальной кассы с комиссией. В модели чистая выручка "
        "от подтвержденных выходов и продаж текущего состава поступает к следующей оценке. Лимит выпуска "
        "проверяется при недоисполнении только его продажи. Для двух сроков защиты и "
        "совокупного лимита берется одновременное недоисполнение всех продаж",
        "",
        "В вымышленном примере отказа полное исполнение проходит. Если одна продаваемая "
        "акция останется, позиция превысит лимит выпуска и команда вернет BLOCK. "
        "В примере исправления из 20 USD начальной кассы резервируется 15,015 USD. "
        "В допустимом пакете остается продажа одной акции, а вместо исходных покупок остаются две покупки "
        "по одной акции. Граница 2/3 уже приводит к превышению кассы",
        "",
        "Доли охватывают только эти условные срезы разработки. Фактическое исполнение, "
        "доступность котировок и годовой VaR остаются UNKNOWN",
    ])
    return "\n".join(text) + "\n"


def _dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write(out, result, examples):
    _dump(out / "summary.json", result)
    (out / "section.md").write_text(section(result), encoding="utf-8")
    for name, example in examples.items():
        _dump(out / f"example_{name}.json", example)
    if result["status"] != "OK":
        return
    records = []
    for book, variants in result["books"].items():
        for arm, item in variants.items():
            records.append(dict(book=book, arm=arm, states=item["states"],
                                **{f"source_{k}": v for k, v in item["source"].items()},
                                **{f"decision_{k}": v for k, v in item["decision"].items()},
                                **{f"full_{k}": v for k, v in item["full_decision"].items()},
                                full_pct=item["full_pct"], allow_pct_of_full=item["allow_pct_of_full"]))
    with (out / "coverage.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: "UNKNOWN" if v is None else v for k, v in record.items()} for record in records)


def main(root, out, data):
    out.mkdir()
    sys.path.insert(0, str(root / "research" / "hq_reviews"))
    examples_dir = Path(__file__).resolve().parent / "examples"
    examples = {
        "blocked": evaluate_document(read_document(examples_dir / "blocked.json")),
        "repair": evaluate_document(read_document(examples_dir / "repair.json"), repair=True),
    }
    try:
        from r150 import feed

        result = summarize(feed.walk(data), feed.scores)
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
