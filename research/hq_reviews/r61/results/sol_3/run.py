"""Повтор предложений, границы правок и кассовой чувствительности R61"""

import argparse
import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

BASE_SHA = "8edb55807aa2eab9f58d904fee6d134ae29f5af6"
HERE = Path(__file__).resolve().parent
R58 = "research/hq_reviews/r58"
R59 = "research/hq_reviews/r59"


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
    common = load_module("r61_locked_common", root / R58 / "common.py")
    common.pins("calendar", "actions")
    return common


def diploma(rows, markers, synthetic):
    from sensitivity import as_usd

    rendered = []
    for key in dict.fromkeys(row["key"] for row in rows):
        base, one, five = (r for r in rows if r["key"] == key)
        origin = base["date_ex"]
        when = f"{origin[8:10]}.{origin[5:7]}"
        rendered.append(f"| {base['symbol']} {when} | {base['amount_usd']} | {base['pending_closes_through_horizon']} | "
                        f"{base['open_right_exposure_usd_sessions']} | {one['open_right_exposure_usd_sessions']} | "
                        f"{five['open_right_exposure_usd_sessions']} |")
    ledger = "\n".join(rendered)
    t_shift = next(m for m in markers if m["symbol"] == "T" and m["delay_sessions"] == 1
                   and m["phase"] == "EXECUTION_CLOSE" and m["date"] == "2020-11-02")
    probe = synthetic["reserve_gate"]
    return f"""## Чувствительность кассы к сроку выплаты дивиденда

Аналитический расчет для календаря американских акций 2020 года. На 100 акций начисляется 100 × d USD по сумме d на одну историческую акцию. До закрытия условной выплаты требование включается в стоимость счета и остается вне кассового резерва. Сумма открытых требований по закрытиям равна стоимости права, умноженной на число закрытий, когда оно еще открыто. Единица измерения - USD × сессии

| Событие | Право, USD | Открытых закрытий при исходном сроке | Исходный срок, USD × сессии | Сдвиг на 1 сессию | Сдвиг на 5 сессий |
|---|---:|---:|---:|---:|---:|
{ledger}

Для T расчетный платеж на закрытии 2 ноября поступает после исполнения пакета, резерв которого определен на сигнале 30 октября. Сдвиг на одну сессию уменьшает модельную кассу к закрытию 2 ноября на {as_usd(abs(t_shift['cash_delta_vs_on_time_micro']))} USD. К началу исполнения и на закрытии сигнала разница в доступной сумме равна нулю. Сдвиг на пять сессий увеличивает срок ожидания. На обеих границах доступная сумма от этой выплаты по-прежнему равна нулю. Для декабрьского MRK все три варианта оставляют право открытым до 30 декабря. Полный срок ожидания за пределами календаря неизвестен

В вымышленном счете перед исполнением имеется {as_usd(probe['opening_cash_micro'])} USD, а резерв на покупку составляет {as_usd(probe['required_reserve_micro'])} USD. Платеж {as_usd(probe['credit_micro'])} USD на закрытии доводит кассу до {as_usd(probe['closing_cash_micro'])} USD. Если пересчитать резерв с этой суммой до сделок, модель ошибочно разрешит одну покупку вместо нуля. Таблица основана на условных суммах и сроках, фактическое зачисление и расходуемость по ним неизвестны
"""


def build(root, common):
    from adapter import PATHS, require
    from audit import original_events, proposal_records, read_scope, verify_boundary
    from examples import exercise
    from sensitivity import calendar_sensitivity

    scenario, terms, grid = read_scope(root, common)
    original, indexed = original_events(root, common)
    summary, markers = calendar_sensitivity(scenario, grid)
    tables = dict(delay_scenarios=summary, decision_cash_markers=markers)
    documents = {}
    path_status = {}
    for path in PATHS:
        proposals = proposal_records(path, scenario, terms, indexed)
        protected, stats = verify_boundary(original, proposals, path)
        documents[f"{path}/proposals"] = proposals
        tables[f"{path}/registry_scope"] = protected
        path_status[path] = stats
    nominal = [r["response"] for r in documents["nominal/proposals"]]
    zero = [r["response"] for r in documents["zero/proposals"]]
    require(nominal == zero, "scenario", "PATH_PROPOSAL_TERMS_MISMATCH")
    actions = load_module("r61_accepted_r59_actions", root / R59 / "results/sol_3/adapter.py").process
    rights = load_module("r61_accepted_r58_rights", root / R58 / "results/sol_3/adapter.py").process
    advance = load_module("r61_accepted_r58_advance", root / R58 / "results/sol_2/adapter.py").process
    examples = exercise(actions, rights, advance)
    documents["synthetic"] = examples
    documents["status"] = dict(calculation="PROPOSALS_AND_CALENDAR_READY", base_sha=BASE_SHA, paths=path_status,
                               real_market_rows_updated=0, same_proposal_terms_across_paths=True, actual_event_completeness="UNKNOWN",
                               joint_price_and_rights_admission="NOT_GRANTED")
    return tables, documents, diploma(summary, markers, examples)


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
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
    limits = dict(annual_slots="NOT_GRANTED", annual_optimization_calls=0, actual_payment="UNKNOWN", actual_spendability="UNKNOWN",
                  historical_data_admission="NOT_GRANTED", strict="STOP", scope="SCENARIO_ONLY")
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
