"""Офлайн-повтор исправлений доступности HET, AGC и CBE."""

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

# Прямой запуск с -I исключает каталог сценария из sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import FUND_VALUATION, TARGETS, UNKNOWN, availability, make_patches

CYCLE = Path("research/hq_reviews/r120")
BASE = "9a3d163790ccc64867dcaa8fc1494f3c75e6b302"
ROOT_URL = f"https://github.com/BolgovAlex/vkr-portfolio-research/blob/{BASE}/"
LOCAL_JOURNAL = Path(__file__).with_name("search_journal.csv")
HET_ACCESSION = "https://www.sec.gov/Archives/edgar/data/858339/0000876661-08-000055.txt"


def _read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def _indexed(path):
    rows = {}
    for line, row in enumerate(_read(path), 2):
        key = row["event_id"]
        if key in rows:
            raise ValueError(f"CONFLICT повтор в {path.name}")
        rows[key] = (line, row)
    return rows


def _input_digests(root, folder):
    manifest = root / CYCLE / "sol_4.sha256"
    expected = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, filename = line.split(maxsplit=1)
        expected[filename] = digest
    names = ("conversions.csv", "bounds.csv", "cutoffs.csv", "funds.csv", "links.csv")
    actual = {name: sha256((folder / name).read_bytes()).hexdigest() for name in names}
    if any(digest != expected.get((CYCLE / "shared" / name).as_posix()) for name, digest in actual.items()):
        raise ValueError("STOP вход не совпал с закрепленной описью")
    return actual


def _journal():
    rows = _read(LOCAL_JOURNAL)
    keys = {(row["case_id"], row["attempt"]) for row in rows}
    budgets = {
        case: {int(row["attempt"]) for row in rows if row["case_id"] == case and row["route"] != "DIRECT_FILING"}
        for case in TARGETS
    }
    if len(keys) != len(rows) or any(row["case_id"] not in TARGETS for row in rows):
        raise ValueError("STOP ключи журнала поиска")
    if any(attempts != {1, 2, 3} for attempts in budgets.values()):
        raise ValueError("STOP нарушен зафиксированный объем адресного поиска")
    return rows


def _source(case, evidence_id, file, line, fact, digest):
    filename = (CYCLE / "shared" / file).as_posix()
    return {
        "evidence_id": evidence_id, "case_id": case,
        "url": f"{ROOT_URL}{filename}#L{line}",
        "document_date": UNKNOWN, "locator": f"{file}, строка {line}, переданная проекция",
        "fact": fact, "sha256": digest[file],
    }


def _unknown_documents(case, patches):
    issue = TARGETS[case].split("-")[0]
    required = {
        "inactive_from": f"Уведомление NYSE о приостановке {issue} с отметкой времени и первой полностью неактивной сессией",
        "last_trade_date": f"Датированный первичный журнал последней регулярной сделки старого выпуска {issue}",
        "gap_close_usd": f"Биржевая строка обычного закрытия {issue} на спорной дате с идентификатором выпуска, временем и условием сделки",
        "gap_price_kind": f"Запись NYSE или CTA, различающая обычное закрытие {issue}, последнюю сделку и оценку",
    }
    return [
        {
            "case_id": case, "field": row["field"], "status": row["status"],
            "required_document": required[row["field"]],
            "effect": "Подтвердить фазу обращения" if row["field"] == "inactive_from" else "Подтвердить вид и дату ценового наблюдения",
        }
        for row in patches if row["status"] != "DOCUMENTED"
    ]


def build(root):
    folder = root / CYCLE / "shared"
    input_digests = _input_digests(root, folder)
    terms, bounds, cutoffs = (_indexed(folder / name) for name in ("conversions.csv", "bounds.csv", "cutoffs.csv"))
    if len(terms) != 10 or terms.keys() != bounds.keys() or not TARGETS.keys() <= terms.keys():
        raise ValueError("STOP неполный набор GAP")
    if set(cutoffs) != (TARGETS.keys() - {case for case in TARGETS if TARGETS[case] == "CBE-201211"}):
        raise ValueError("STOP несовпадение назначенных границ")
    expected_links = [row for row in _read(folder / "links.csv") if row["url"] == HET_ACCESSION]
    if len(expected_links) != 1 or expected_links[0]["issue"] != "HET-200801":
        raise ValueError("STOP адрес подачи NYSE расходится с описью")

    funds = defaultdict(list)
    fund_lines = {}
    for line, row in enumerate(_read(folder / "funds.csv"), 2):
        key = (row["event_id"], row["fund"])
        funds[row["event_id"]].append(row)
        if key in fund_lines or TARGETS.get(row["event_id"]) != "CBE-201211":
            raise ValueError("CONFLICT дубликат оценки или чужой выпуск")
        fund_lines[key] = line

    tables = {"patches": [], "sources": [], "availability": [], "other_marks": [], "unresolved": []}
    journal = _journal()
    if [row["address_or_query"] for row in journal if row["route"] == "DIRECT_FILING"] != [HET_ACCESSION]:
        raise ValueError("STOP адрес подачи в журнале")
    for case in TARGETS:
        _, term = terms[case]
        bound_line, bound = bounds[case]
        cutoff_line, cutoff = cutoffs.get(case, (None, None))
        patches, accepted = make_patches(term, bound, cutoff, funds.get(case, []))
        tables["patches"].extend(patches)
        tables["unresolved"].extend(_unknown_documents(case, patches))
        for on in sorted({term["gap"], bound["economic_from"]}):
            tables["availability"].append(availability(term, bound, patches, patches, on))
        if cutoff is not None:
            description = (
                "Сохранилась дата остановки NYSE 28.01.2008, время внутри сессии открыто. "
                "Дата последней положительной архивной отметки 25.01.2008"
                if term["issue"] == "HET-200801" else
                "Момент прекращения торгов 29.08.2001 открыт. Дата последней положительной архивной отметки 28.08.2001"
            )
            tables["sources"].append(_source(
                case, f"{term['issue']}-CUTOFF-CONTEXT", "cutoffs.csv", cutoff_line, description, input_digests,
            ))
        else:
            tables["sources"].append(_source(
                case, "CBE-BOUNDS", "bounds.csv", bound_line,
                "Переданная первая полностью неактивная регулярная сессия CBE датирована 03.12.2012", input_digests,
            ))
        for row in accepted:
            fund_line = fund_lines[case, row["fund"]]
            tables["sources"].append(_source(
                case, "CBE-FUND-VALUATIONS", "funds.csv", fund_line,
                f"Фонд {row['fund']} показывает оценку {row['unit_price']} USD на старую акцию на {row['as_of_date']}",
                input_digests,
            ))
            tables["other_marks"].append({
                "case_id": case, "date": row["as_of_date"], "fund": row["fund"], "kind": FUND_VALUATION,
                "usd_per_old_share": Fraction(row["unit_price"]), "regular_close_usable": False,
                "execution_allowed": False, "evidence_id": "CBE-FUND-VALUATIONS",
            })
    tables["search_log"] = journal
    return tables


def _machine(value):
    if value is None:
        return UNKNOWN
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, dict):
        return {key: _machine(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_machine(item) for item in value]
    return value


def summarize(root, result):
    states = Counter(row["status"] for row in result["patches"])
    changed = [
        row for row in result["patches"] if row["status"] == "DOCUMENTED" and row["new"] != row["old"]
    ]
    return {
        "base_sha": BASE,
        "input_manifest": (CYCLE / "sol_4.sha256").as_posix(),
        "input_manifest_sha256": sha256((root / CYCLE / "sol_4.sha256").read_bytes()).hexdigest(),
        "search_journal_sha256": sha256(LOCAL_JOURNAL.read_bytes()).hexdigest(),
        "searches_per_case": {case: sum(
            row["case_id"] == case and row["route"] != "DIRECT_FILING" for row in result["search_log"]
        ) for case in TARGETS},
        "stop_access_routes": sum(row["result"] == "STOP_ACCESS" for row in result["search_log"]),
        "patch_status": dict(states),
        "documented_changes": changed,
        "fund_observations": len(result["other_marks"]),
        "confirmed_new_primary_closes": 0,
        "actual_execution": UNKNOWN,
        "historical_availability": UNKNOWN,
        "market_run": "STOP",
        "wind_requests": 0,
    }


def section(data):
    cbe_bounds = f"{ROOT_URL}{CYCLE}/shared/bounds.csv#L11"
    cbe_marks = f"{ROOT_URL}{CYCLE}/shared/funds.csv"
    agc_cutoff = f"{ROOT_URL}{CYCLE}/shared/cutoffs.csv#L2"
    het_cutoff = f"{ROOT_URL}{CYCLE}/shared/cutoffs.csv#L3"
    return "\n".join((
        "# Что можно применять к старым бумагам HET, AGC и CBE",
        "",
        "Патч устанавливает вид отметки CBE на 30.11.2012 как FUND_VALUATION. Все пять фондов "
        "сохранили 74,50 USD на старую акцию. Эта величина передана отдельным наблюдением с датой, "
        "источником и запретом применения как обычного закрытия. gap_close_usd остается UNKNOWN. "
        f"Ранее подтвержденная первая неактивная регулярная сессия CBE 03.12.2012 сохранена. [Оценки]({cbe_marks}), [граница]({cbe_bounds})",
        "",
        "Для HET известен день остановки NYSE 28.01.2008. Час остановки, полная неторговая сессия "
        "в этот день, последний фактический принт и номинальный Close остаются UNKNOWN. "
        "Предшествующая положительная архивная отметка относится к 25.01.2008. "
        f"Прямой доступ к закрепленной подаче NYSE получил HTTP 403. [Подача]({HET_ACCESSION}), [переданное свидетельство]({het_cutoff})",
        "",
        "Для AGC дата 28.08.2001 относится к предыдущей положительной архивной отметке. "
        "Торговый режим открытия 29.08.2001, час снятия, последняя сделка и обычный Close "
        f"остаются UNKNOWN. Датированный индекс SEC по форме 25 недоступен с HTTP 403. [Переданное свидетельство]({agc_cutoff})",
        "",
        "## Что получает программа",
        "",
        "| Выпуск | Дата пропуска и режим учета | Первое уже известное экономическое открытие | Условие на старую акцию |",
        "| --- | --- | --- | --- |",
        "| AGC | 29.08.2001, PENDING, исходный остаток сохраняется | 30.08.2001 | Право на 0,5790 акции AIG |",
        "| HET | 28.01.2008, PENDING, дата остановки известна без часа | 29.01.2008 | Право на 90,00 USD |",
        "| CBE | 30.11.2012, PENDING, доступна оценка фонда | 03.12.2012 | Право на 39,15 USD и 0,77479 акции ETN |",
        "",
        "До известной границы программа сохраняет старую запись с неподтвержденной ценой и блокирует "
        "заявку по спорному остатку. На подтвержденном экономическом открытии доступное к продаже "
        "количество старого выпуска равно нулю. Программа передает условие права на одну старую акцию. "
        "Поставка, зачисление, фактическое количество держателя и исполнение остаются UNKNOWN. "
        "Весь патч применяется ретроспективно. Для использования на историческом сигнале нужно время "
        "публикации версии. Рыночный расчет STOP",
        "",
        "Чтобы заполнить первую неактивную сессию HET и AGC, нужен официальный журнал приостановки "
        "с временем начала. Для последней сделки и обычного закрытия по всем трем выпускам нужна "
        "строка биржи по историческому выпуску и дате с типом сделки, временем и номинальной ценой. "
        "Датированный индекс SEC не предоставил этих строк. [Журнал поиска](search_log.csv), "
        "[недостающие документы](unresolved.csv), [патч](patches.csv), [применение](availability.csv)",
    )) + "\n"


def run(root, out):
    result = build(root)
    summary = summarize(root, result)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in result.items():
        with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows({key: _machine(value) for key, value in row.items()} for row in rows)
    (out / "summary.json").write_text(
        json.dumps(_machine(summary), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run(args.root, args.out)
