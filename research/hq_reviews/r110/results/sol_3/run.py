"""Сверка полной доходности и измерение пересмотров на учебной ленте R110."""

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
import gzip
from hashlib import file_digest
import json
from pathlib import Path
import sys

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from total import EVENT_FIELDS, total

INPUT_REVISION = "d9972a13ce8cf3ef0d4a2895d3c919af515b03db"
PREFIX = Path("research/hq_reviews/r110")
MANIFEST_HASH = "f97f0296c45e84db85e3b255cebf3f7fe134d06ae4fcdefa5bb8f990528e21ae"
KEYS = tuple(f"X{n:02}" for n in range(24))
LAST = 599
INDEX_FIELDS = ("key", "end", "asof")
INTERVAL_FIELDS = ("end", "known_at_end", "known_final", "newly_known", "changed")
EXAMPLES = (("X00", 300), ("X14", 281), ("X15", 399), ("X16", 423))
SIGNS = ("NEG", "ZERO", "POS")
SCOPE = {
    "data": "SYNTHETIC_ONLY",
    "real_market_operations": "STOP",
    "real_total_return_and_broker_cash": "UNKNOWN",
    "completed_market_years_added": 0,
}


class InputMissing(ValueError):
    """Отсутствует строка или файл обязательной описи."""


@dataclass(frozen=True)
class Observation:
    key: str
    end: int
    asof: int
    p0: int | None
    p1: int | None
    event: dict | None
    value: Fraction | None

    @property
    def price_return(self):
        if self.p0 is None or self.p1 is None:
            return None
        return Fraction(self.p1, self.p0) - 1

    @property
    def unknown_reason(self):
        if self.value is not None:
            return None
        if self.p0 is None:
            return "P0_MISSING"
        if self.event is None:
            return "EVENT_MISSING"
        if self.event["complete"] == 0:
            return "EVENT_INCOMPLETE"
        return "P1_MISSING"


def sha256(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def verify_inputs(repo):
    manifest = repo / PREFIX / "sol_3.sha256"
    if sha256(manifest) != MANIFEST_HASH:
        raise ValueError("хеш sol_3.sha256 изменился")
    declared = {name: digest for digest, name in (
        line.split() for line in manifest.read_text(encoding="utf-8").splitlines()
    )}
    inputs = {}
    for entry in ("sol_3-paths.txt", "shared/normalized.csv.gz", "shared/returns.csv.gz"):
        relative = PREFIX / entry
        digest = sha256(repo / relative)
        if digest != declared[str(relative)]:
            raise ValueError(f"хеш входа изменился - {entry}")
        inputs[entry] = digest
    return {"revision": INPUT_REVISION, "manifest_sha256": MANIFEST_HASH, "sha256": inputs}


def with_indices(path, fields):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != list(fields):
            raise ValueError(f"{path.name} - нарушена схема полей")
        seen = set()
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"{path.name} - неверное число полей в строке {reader.line_num}")
            key, end, asof = row["key"], int(row["end"]), int(row["asof"])
            index = key, end, asof
            if key not in KEYS or not 1 <= end <= asof <= min(end + 2, LAST):
                raise ValueError(f"{path.name} - ключ вне сетки {index}")
            if index in seen:
                raise ValueError(f"{path.name} - повтор {index}")
            seen.add(index)
            yield index, row


def optional_int(row, field):
    return int(row[field]) if row[field] != "" else None


def load_and_compare(shared):
    reference = {}
    for index, row in with_indices(shared / "returns.csv.gz", (*INDEX_FIELDS, "numerator", "denominator")):
        numerator = optional_int(row, "numerator")
        denominator = optional_int(row, "denominator")
        if numerator is None and denominator is None:
            reference[index] = None
        elif numerator is not None and denominator is not None and denominator > 0:
            reference[index] = Fraction(numerator, denominator)
        else:
            raise ValueError(f"returns.csv.gz - неполная или неверная дробь {index}")

    fields = (*INDEX_FIELDS, "p0", "p1", *EVENT_FIELDS)
    observations = {}
    for index, row in with_indices(shared / "normalized.csv.gz", fields):
        p0, p1 = (optional_int(row, field) for field in ("p0", "p1"))
        event = None
        if any(row[field] != "" for field in EVENT_FIELDS):
            event = {"mode": row["mode"], **{f: optional_int(row, f) for f in EVENT_FIELDS[1:]}}
        try:
            value = total(p0, p1, event)
        except ValueError as error:
            raise ValueError(f"normalized.csv.gz - {index} - {error}") from error
        if index not in reference:
            raise InputMissing(f"нет контрольной строки returns.csv.gz {index}")
        if value != reference[index]:
            raise ValueError(f"несовпадение полной доходности {index} - {value} и {reference[index]}")
        observations[index] = Observation(*index, p0, p1, event, value)
    for key in KEYS:
        for end in range(1, LAST + 1):
            for asof in range(end, min(end + 2, LAST) + 1):
                index = key, end, asof
                if index not in observations:
                    raise InputMissing(f"нет исходной строки normalized.csv.gz {index}")
    return observations


def sign(value):
    if value is None:
        return "UNKNOWN"
    if value < 0:
        return "NEG"
    return "POS" if value > 0 else "ZERO"


def latest_comparison(observation):
    price = observation.price_return
    value = observation.value
    delta = cash = shares = None
    if price is not None and value is not None:
        event = observation.event
        cash = Fraction(event["cash"], observation.p0)
        shares = (Fraction(event["num"], event["den"]) - 1) * (1 + price)
        delta = value - price
        if delta != cash + shares:
            raise ValueError(f"не сходится разложение - {observation.key} {observation.end}")
    return {
        "key": observation.key, "end": observation.end, "asof": observation.asof,
        "mode": observation.event["mode"] if observation.event is not None else None,
        "total_status": "OK" if value is not None else "UNKNOWN",
        "unknown_reason": observation.unknown_reason,
        "price_return": price, "total_return": value,
        "difference": delta, "cash_effect": cash, "share_effect": shares,
        "price_sign": sign(price), "total_sign": sign(value),
    }


def sensitivity_cases(observation):
    value, event = observation.value, observation.event
    scenarios = []
    if (value is not None and event["mode"] == "LIVE"
            and event["num"] != event["den"] and event["cash"] > 0):
        scenarios.append(("DOUBLE_CASH_AFTER_SPLIT", value + Fraction(event["cash"], observation.p0)))
    if observation.p0 is not None and observation.p1 is None:
        scenarios.append(("FORCE_LOSS_WHEN_P1_MISSING", Fraction(-1)))
    for scenario, alternative in scenarios:
        yield {
            "key": observation.key, "end": observation.end, "asof": observation.asof,
            "scenario": scenario, "base_return": value, "alternative_return": alternative,
            "difference": alternative - value if value is not None else None,
            "base_sign": sign(value), "alternative_sign": sign(alternative),
        }


def compare_versions(first, last):
    before, after = first.value, last.value
    if before == after:
        return None
    if before is None:
        status = "NEWLY_KNOWN"
    elif after is None:
        status = "BECAME_UNKNOWN"
    else:
        status = "CHANGED"
    changed_inputs = "|".join(
        name for name in ("p0", "p1", "event") if getattr(first, name) != getattr(last, name)
    )
    return {
        "key": first.key, "end": first.end, "asof_final": last.asof, "status": status,
        "return_at_end": before, "return_final": after,
        "difference": after - before if status == "CHANGED" else None,
        "sign_at_end": sign(before), "sign_final": sign(after),
        "reason_at_end": first.unknown_reason, "reason_final": last.unknown_reason,
        "changed_inputs": changed_inputs,
    }


def example_rows(observations):
    for key, end in EXAMPLES:
        for asof in range(end, min(end + 2, LAST) + 1):
            obs = observations[key, end, asof]
            yield {
                "key": key, "end": end, "asof": asof,
                "p0_cents": obs.p0, "p1_cents": obs.p1,
                **{field: (obs.event or {}).get(field) for field in EVENT_FIELDS},
                "price_return": obs.price_return, "total_return": obs.value,
                "status": "OK" if obs.value is not None else "UNKNOWN",
                "unknown_reason": obs.unknown_reason,
            }


def analyze(observations):
    intervals, comparisons, revisions, scenarios = [], [], [], []
    for end in range(1, LAST + 1):
        counts = Counter()
        for key in KEYS:
            first = observations[key, end, end]
            final = observations[key, end, min(end + 2, LAST)]
            counts["known_at_end"] += int(first.value is not None)
            counts["known_final"] += int(final.value is not None)
            revision = compare_versions(first, final)
            if revision is not None:
                counts[revision["status"].lower()] += 1
                revisions.append(revision)
            comparisons.append(latest_comparison(final))
            scenarios.extend(sensitivity_cases(final))
        intervals.append({"end": end, **{name: counts[name] for name in INTERVAL_FIELDS[1:]}})
    return {
        "intervals": intervals, "latest_effects": comparisons, "revisions": revisions,
        "scenarios": scenarios, "examples": list(example_rows(observations)),
    }


def differences(rows):
    comparable = [row for row in rows if row["difference"] is not None]
    changed = [row for row in comparable if row["difference"] != 0]
    return {
        "comparable": len(comparable), "changed": len(changed),
        "positive": sum(row["difference"] > 0 for row in changed),
        "negative": sum(row["difference"] < 0 for row in changed),
        "max_absolute": max(changed, key=lambda row: abs(row["difference"]), default=None),
        "mean_absolute_pp_among_changes": (
            display_rate(sum(abs(row["difference"]) for row in changed) / len(changed), 6, separator=".")
            if changed else None
        ),
    }


def summarize(observations, tables, inputs):
    intervals = tables["intervals"]
    comparisons = tables["latest_effects"]
    revisions = tables["revisions"]
    scenarios = tables["scenarios"]
    known_variants = sum(obs.value is not None for obs in observations.values())
    version_counts = Counter(row["status"] for row in revisions)
    compare_counts = Counter((row["price_sign"], row["total_sign"]) for row in comparisons)
    matrix = {
        left: {right: compare_counts[left, right] for right in SIGNS}
        for left in SIGNS
    }
    known_end = sum(row["known_at_end"] for row in intervals)
    known_final = sum(row["known_final"] for row in intervals)
    if known_final != known_end + version_counts["NEWLY_KNOWN"] - version_counts["BECAME_UNKNOWN"]:
        raise ValueError("не сходится покрытие крайних версий")
    known_changes = [row for row in revisions if row["status"] == "CHANGED"]
    paired = [row for row in comparisons if row["difference"] is not None]
    double_cash = [row for row in scenarios if row["scenario"] == "DOUBLE_CASH_AFTER_SPLIT"]
    forced_loss = [row for row in scenarios if row["scenario"] == "FORCE_LOSS_WHEN_P1_MISSING"]
    return {
        "status": "OK", "scope": SCOPE, "runtime": "CPython 3.13", "inputs": inputs,
        "units": {"prices": "synthetic_cents", "cash": "synthetic_cents_per_old_share", "returns": "exact_ratio"},
        "variants": {
            "checked": len(observations), "matched": len(observations),
            "known": known_variants, "unknown": len(observations) - known_variants,
        },
        "coverage": {
            "intervals": len(intervals), "keys": len(KEYS), "key_end_pairs": len(comparisons),
            "known_at_end": known_end, "known_final": known_final,
            "unknown_at_end": len(comparisons) - known_end, "unknown_final": len(comparisons) - known_final,
            "newly_known": version_counts["NEWLY_KNOWN"], "became_unknown": version_counts["BECAME_UNKNOWN"],
            "changed": version_counts["CHANGED"],
            "unknown_final_reasons": dict(sorted(Counter(
                row["unknown_reason"] for row in comparisons if row["total_return"] is None
            ).items())),
        },
        "revisions": {
            **differences(known_changes),
            "sign_changes": sum(row["sign_at_end"] != row["sign_final"] for row in known_changes),
            "changed_inputs": dict(sorted(Counter(row["changed_inputs"] for row in known_changes).items())),
            "sign_transitions": dict(sorted(Counter(
                f"{row['sign_at_end']}->{row['sign_final']}" for row in known_changes
            ).items())),
        },
        "latest_comparison": {
            **differences(comparisons),
            "price_known_total_unknown": sum(compare_counts[s, "UNKNOWN"] for s in SIGNS),
            "total_known_price_unknown": sum(compare_counts["UNKNOWN", s] for s in SIGNS),
            "both_unknown": compare_counts["UNKNOWN", "UNKNOWN"],
            "cash_nonzero": sum(row["cash_effect"] != 0 for row in paired),
            "share_effect_nonzero": sum(row["share_effect"] != 0 for row in paired),
            "cash_and_share_nonzero": sum(
                row["cash_effect"] != 0 and row["share_effect"] != 0 for row in paired
            ),
            "opposite_signs": matrix["NEG"]["POS"] + matrix["POS"]["NEG"],
            "from_zero": matrix["ZERO"]["NEG"] + matrix["ZERO"]["POS"],
            "to_zero": matrix["NEG"]["ZERO"] + matrix["POS"]["ZERO"],
            "sign_matrix": matrix,
        },
        "sensitivity": {
            "double_cash_after_split": {
                "cases": len(double_cash), **differences(double_cash),
                "sign_changes": sum(row["base_sign"] != row["alternative_sign"] for row in double_cash),
            },
            "force_loss_when_p1_missing": {
                "cases": len(forced_loss), **differences(forced_loss),
                "unknown_replaced": sum(row["base_return"] is None for row in forced_loss),
                "known_unchanged": sum(row["base_return"] == row["alternative_return"] for row in forced_loss),
                "known_sign_changes": sum(
                    row["base_return"] is not None and row["base_sign"] != row["alternative_sign"]
                    for row in forced_loss
                ),
            },
        },
    }


def display_rate(value, places=2, *, separator=","):
    as_percent = Decimal(value.numerator) * 100 / Decimal(value.denominator)
    return f"{as_percent:.{places}f}".replace(".", separator)


def signed_rate(value, places=2):
    prefix = "+" if value > 0 else ""
    return prefix + display_rate(value, places)


def mark(row, field):
    return str(row[field]) if row[field] is not None else "нет"


def count_label(number):
    return f"{number:,}".replace(",", " ")


def event_label(row):
    if row["mode"] is None:
        return "событие отсутствует"
    return f"{row['mode']}, {row['num']}/{row['den']}, выплата {row['cash']}, полнота {row['complete']}"


def return_label(row):
    value = row["total_return"]
    return f"{signed_rate(value)}%" if value is not None else "UNKNOWN"


def build_section(summary, tables):
    variants = summary["variants"]
    coverage = summary["coverage"]
    revisions = summary["revisions"]
    compare = summary["latest_comparison"]
    double_cash = summary["sensitivity"]["double_cash_after_split"]
    forced_loss = summary["sensitivity"]["force_loss_when_p1_missing"]
    largest_revision = revisions["max_absolute"]
    largest_gap = compare["max_absolute"]
    split_error = double_cash["max_absolute"]
    forced_error = forced_loss["max_absolute"]
    x00 = next(row for row in tables["latest_effects"] if (row["key"], row["end"]) == EXAMPLES[0])

    matrix = compare["sign_matrix"]
    labels = {"NEG": "Отрицательная", "ZERO": "Нулевая", "POS": "Положительная"}
    matrix_rows = "\n".join(
        f"| {labels[left]} | " + " | ".join(count_label(matrix[left][right]) for right in SIGNS) + " |"
        for left in SIGNS
    )
    examples = []
    for key, end in EXAMPLES:
        rows = [row for row in tables["examples"] if (row["key"], row["end"]) == (key, end)]
        initial, last = rows[0], rows[-1]
        examples.append(
            f"| {key}, {end} | {mark(initial, 'p0_cents')} / {mark(initial, 'p1_cents')} | "
            f"{event_label(initial)} | {return_label(initial)} | "
            f"{last['asof']}, {event_label(last)} | {return_label(last)} |"
        )
    example_grid = "\n".join(examples)

    return rf"""## Полная доходность после корпоративного события

Для признаков используется срез, доступный на закрытии собственной даты. Для метки интервала используется последняя версия цен и сводного события, опубликованная к дате запроса этой метки. При начальной цене $p_0$, конечной цене $p_1$, количестве акций $n/d$ и выплате $c$ на одну старую акцию полная доходность равна $R=((n/d)p_1+c)/p_0-1$. При подтвержденном денежном выходе остается $R=c/p_0-1$. Неполное или отсутствующее событие оставляет метку неизвестной. Подтвержденная нулевая компенсация дает доходность -100%

Проверено {count_label(variants['checked'])} вариантов даты доступности, все совпали с контрольной таблицей, включая {count_label(variants['unknown'])} UNKNOWN. Среди {count_label(coverage['key_end_pairs'])} пар выпуска и конца интервала к закрытию полная доходность известна для {count_label(coverage['known_at_end'])}, а в последнем разрешенном срезе для {count_label(coverage['known_final'])}. Поздние сообщения сделали доступной {coverage['newly_known']} метку. Еще на {coverage['changed']} интервалах пересмотрели уже известную доходность. В {revisions['sign_transitions'].get('POS->NEG', 0)} случаях она сменила знак с плюса на минус. Среди этих пересмотров {revisions['changed_inputs'].get('event', 0)} пришлись на сводное событие, {revisions['changed_inputs'].get('p0', 0)} на начальную и {revisions['changed_inputs'].get('p1', 0)} на конечную цену. Наибольший сдвиг получен у {largest_revision['key']} на интервале до {largest_revision['end']}, {signed_rate(largest_revision['return_at_end'])}% на закрытии и {signed_rate(largest_revision['return_final'])}% к шагу {largest_revision['asof_final']}, разность {signed_rate(largest_revision['difference'])} п.п. [Срезы и пересмотры](intervals.csv), [строки изменений](revisions.csv)

Для разложения нужны обе цены и подтвержденное событие. Из полной доходности вычитается ценовая $R_p=p_1/p_0-1$. Разность равна $c/p_0+(n/d-1)p_1/p_0$. В последнем срезе это условие выполнено для {count_label(compare['comparable'])} пар. Разность отлична от нуля у {count_label(compare['changed'])}, из них {count_label(compare['positive'])} с положительной и {compare['negative']} с отрицательной поправкой. Денежное слагаемое отлично от нуля у {count_label(compare['cash_nonzero'])} пар, поправка на число акций у {compare['share_effect_nonzero']}. У {largest_gap['key']} на шаге {largest_gap['end']} после обратного дробления ценовые {signed_rate(largest_gap['price_return'])}% соответствуют полной доходности {signed_rate(largest_gap['total_return'])}%, поправка {signed_rate(largest_gap['difference'])} п.п. [Разложение по выпускам](latest_effects.csv)

| Знак ценовой доходности | Полная отрицательная | Полная нулевая | Полная положительная |
| --- | ---: | ---: | ---: |
{matrix_rows}

Противоположный знак установлен в {compare['opposite_signs']} случае, у X00 на шаге 300. Ценовые {signed_rate(x00['price_return'])}% превращаются в {signed_rate(x00['total_return'])}% после подтверждения. Из разности {signed_rate(x00['difference'])} п.п. изменение количества объясняет {signed_rate(x00['share_effect'])} п.п., выплата {signed_rate(x00['cash_effect'])} п.п. Переходов из нуля или в ноль среди сопоставимых пар нет. Еще у {compare['total_known_price_unknown']} интервалов подтвержден денежный исход при отсутствующей конечной цене, поэтому их нет в таблице знаков

| Выпуск, конец | Цены на дату конца, центы | Событие на дату конца | Полная доходность тогда | Последняя дата и событие | Полная доходность в последнем срезе |
| --- | --- | --- | --- | --- | --- |
{example_grid}

У X00 на шагах 300 и 301 полнота равна нулю, значение 14% становится доступно только на шаге 302. У X14 сообщение о выкупе появляется после двух шагов ожидания и подтверждает положительную полную доходность при пустой конечной цене. У X15 нулевая компенсация подтверждена уже на шаге 399. Для X16 номинал в записи есть, подтверждения полноты к шагу 425 нет, исход остается UNKNOWN [Версии четырех примеров](examples.csv)

В проверке двойного учета выплата добавлена еще раз только в отдельном сценарии с дроблением и положительной выплатой. Для {split_error['key']} это подняло бы полную доходность с {signed_rate(split_error['base_return'])}% до {signed_rate(split_error['alternative_return'])}%, ошибка {signed_rate(split_error['difference'])} п.п. Отдельная подстановка -100% при известной начальной и пустой конечной цене охватила бы {forced_loss['cases']} интервала. Она создала бы {forced_loss['unknown_replaced']} искусственных меток и сменила бы знак {forced_loss['known_sign_changes']} подтвержденных денежных исходов. У {forced_error['key']} это заменило бы {signed_rate(forced_error['base_return'])}% на -100%, ошибка {signed_rate(forced_error['difference'])} п.п. Единственное совпадение среди известных исходов дает X15 с подтвержденной нулевой компенсацией [Отдельные проверки ошибок](scenarios.csv)

Расчет применен к одной вымышленной ленте из 24 выпусков. Поздние значения используются только после собственной даты доступности, а граница наблюдения для последних интервалов равна шагу 599. Выплаты входят как права по номиналу. Фактическое зачисление, возможность расходовать деньги и применимость таких сроков к поставщику или брокеру остаются UNKNOWN
"""


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def encode_fraction(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(f"неподдерживаемый тип {type(value).__name__}")


def write_json(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, default=encode_fraction) + "\n",
        encoding="utf-8",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not args.repo.is_absolute():
        parser.error("нужен абсолютный путь к корню Git")
    args.output.mkdir(parents=True, exist_ok=False)
    try:
        inputs = verify_inputs(args.repo)
        observations = load_and_compare(args.repo / PREFIX / "shared")
        tables = analyze(observations)
        summary = summarize(observations, tables, inputs)
        section = build_section(summary, tables)
    except (OSError, EOFError, ValueError, csv.Error) as error:
        status = "UNKNOWN" if isinstance(error, (FileNotFoundError, InputMissing)) else "STOP"
        if isinstance(error, OSError):
            reason = "вход недоступен" if status == "UNKNOWN" else "ошибка чтения входа"
        else:
            reason = str(error)
        write_json(args.output / "summary.json", {
            "status": status, "reason": reason, "scope": SCOPE, "input_revision": INPUT_REVISION,
        })
        (args.output / "section.md").write_text(f"{status} - {reason}\n", encoding="utf-8")
        print(f"{status} - {reason}", file=sys.stderr)
        return 2

    for name, rows in tables.items():
        write_csv(args.output / f"{name}.csv", rows)
    (args.output / "section.md").write_text(section, encoding="utf-8")
    write_json(args.output / "summary.json", summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
