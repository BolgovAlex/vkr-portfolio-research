"""Повтор анализа сроков, условий номинального дивиденда и искусственных счетов"""

import argparse
import csv
import hashlib
import importlib.util
import json
from decimal import Decimal
from pathlib import Path
import sys

BASE_SHA = "420c1d52d0cd59f5416fecd43e2ba38f07df8ae9"
HERE = Path(__file__).resolve().parent
R58 = "research/hq_reviews/r58"


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def verify_pins(root):
    from adapter import require

    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, relative = line.split()
        path = root / relative
        require(path.is_file() and not path.is_symlink(), relative, "PINNED_FILE_MISSING", "UNKNOWN")
        require(hashlib.sha256(path.read_bytes()).hexdigest() == expected, relative, "PINNED_SHA256_CHANGED")
    common = load_module("r60_pinned_common", root / R58 / "common.py")
    common.pins("calendar", "actions")
    return common


def short_date(day):
    return f"{day[8:10]}.{day[5:7]}.{day[:4]}" if day != "UNKNOWN" else "вне окна"


def usd(micro, places=2):
    return f"{Decimal(micro) / 1_000_000:.{places}f}".replace(".", ",")


def diploma(rows, figures):
    sale, edge = figures["sale_on_ex"], figures["buy_on_ex_year_edge"]
    table_rows = []
    for r in rows:
        dates = [short_date(r[key]) for key in ("origin", "planned_locator", "model_pay_close", "first_later_session_open")]
        signal = short_date(r["first_signal_with_model_cash"])
        table_rows.append(f"| {r['symbol']} | {' | '.join(dates)} | {signal} | {r['pending_closes_in_scope']} | {r['pending_signal_dates']} |")
    table = "\n".join(table_rows)
    return f"""## Когда дивидендное право становится доступной кассой

Вопрос для календаря американских акций 2020 года состоит в том, сколько закрытий и решений разделяют начисление и условное использование выплаты. Пусть q - число акций до торгов в дату ex, d - номинальный дивиденд на акцию. Начисление добавляет q × d к стоимости счета. При допуске планового срока модель переводит ту же сумму из требования в кассу на первом закрытии в этот срок или позже. Приобретение на эти деньги возможно после зачисления, при следующем определении резерва

**Аналитический вывод по календарю и трем срокам из указателя выплат**

| Выпуск | Дата ex | Срок из указателя | Условная выплата на закрытии | Первое открытие после выплаты | Первый сигнал с этой кассой | Закрытий с открытым правом | Сигналов с открытым правом |
|---|---|---|---|---|---|---:|---:|
{table}

Для T выплата приходится на закрытие 2 ноября. Резерв пакета на эту дату определяется на закрытии 30 октября, где q × d остается в требованиях. Для декабрьского MRK число 12 относится к наблюдаемым закрытиям по 30 декабря. На этой границе открытая сумма равна q × d при положительной позиции до торгов. Числа 16, 17 и 12 умножаются на q × d, если измерять накопленный остаток в долларах по закрытиям. Суммы на акцию и фактическая расходуемость из указателя неизвестны

**Искусственный пример учета**

При продаже десяти акций в дату ex с дивидендом 0,25 USD сохраняется требование {usd(sale['cash_overstatement_at_open_micro'])} USD. До закрытия платежной сессии из этой суммы в кассу входит 0 USD. Свободных {usd(sale['cash_before_pay_session_micro'])} USD недостаточно для резерва {usd(sale['required_reserve_micro'], 3)} USD на один лот. Досрочный перевод в кассу дает {usd(sale['cash_after_pay_close_micro'])} USD и ошибочно разрешает покупку. Двойная запись выплаты и требования завысила бы стоимость на {usd(sale['duplicate_claim_nav_overstatement_micro'])} USD. В другом искусственном счете покупка двух акций в дату ex оставляет право по прежним трем акциям. На границе года открыты {usd(edge['cutoff']['result']['account']['rights'][0]['amount_micro'], 3)} USD с январским сроком
"""


def build(root, common):
    from examples import exercise
    from timing import analyse_real_inputs

    tables, documents = analyse_real_inputs(root, common)
    rights = load_module("r60_accepted_r58_rights", root / R58 / "results/sol_3/adapter.py").process
    advance = load_module("r60_accepted_r58_advance", root / R58 / "results/sol_2/adapter.py").process
    examples, ledger = exercise(rights, advance)
    tables["synthetic_ledger"] = ledger
    documents["synthetic"] = examples
    timing = tables["payment_timing"]
    dependencies = tables["dependencies"]
    documents["status"] = dict(
        calculation="TIMING_AND_SYNTHETIC_PROOF_READY", base_sha=BASE_SHA, last_calendar_date="2020-12-30",
        real_dividend_candidates_admitted=0, conditional_blockers=len(dependencies),
        monetary_blockers=sum(r["if_positive_position"] == "STOP_DIVIDEND_TERMS" for r in dependencies),
        basis_blockers=sum(r["if_positive_position"] == "STOP_BASIS" for r in dependencies),
        possible_positive_positions=sum(r["pre_ex_quantity_on_reached_path"] == "POSSIBLE_POSITIVE_UNKNOWN" for r in dependencies),
        d20_locators=len(timing), d21_matches=0, d20_amounts="UNKNOWN", source_admission="NOT_GRANTED",
        first_possible_dividend_blocker=timing[0]["key"],
    )
    return tables, documents, diploma(timing, examples)


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def write_csv(path, rows):
    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    sys.path.insert(0, str(HERE))
    from adapter import Refusal, require

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    require(not any(args.output.iterdir()), "output", "EXPECTED_EMPTY_DIRECTORY")
    limits = dict(annual_slots="NOT_GRANTED", actual_payment="UNKNOWN", actual_spendability="UNKNOWN", strict="STOP",
                  annual_optimization_calls=0)
    try:
        tables, docs, chapter = build(args.root, verify_pins(args.root))
    except (ValueError, KeyError, OSError) as exc:
        issue = exc.issue if isinstance(exc, Refusal) else {"key": "inputs", "reason": str(exc)}
        write_json(args.output / "status.json", dict(**limits, base_sha=BASE_SHA, calculation="STOP", result="UNKNOWN", issues=[issue]))
        raise SystemExit(f"STOP {issue['key']} {issue['reason']}") from exc
    docs["status"].update(limits)
    for name, data in tables.items():
        write_csv(args.output / f"{name}.csv", data)
    for name, data in docs.items():
        write_json(args.output / f"{name}.json", data)
    (args.output / "diploma.md").write_text(chapter, encoding="utf-8")


if __name__ == "__main__":
    main()
