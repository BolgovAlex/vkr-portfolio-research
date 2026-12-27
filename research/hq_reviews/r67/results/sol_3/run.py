"""Повтор независимой статической карты и вымышленных прав"""

import csv
import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path
from importlib.util import module_from_spec, spec_from_file_location

HERE = Path(__file__).resolve().parent
REVISION = "55c46ddf45a8c58dd33cad91bcb1a2587fcdd8b1"
HQ = "research/hq_reviews"
R25 = f"{HQ}/r25"


def module(name, path):
    spec = spec_from_file_location(name, path)
    result = module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


adapter = module("r67_sol_3_adapter", HERE / "adapter.py")
dependency = module("r67_sol_3_dependency", HERE / "dependency.py")
synthetic = module("r67_sol_3_synthetic", HERE / "synthetic.py")
rules = adapter.rules


def pins(root):
    manifest = HERE / "inputs.sha256"
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        path = root / relative
        adapter.need(path.is_file() and not path.is_symlink(), relative, "MISSING_PINNED_FILE", "UNKNOWN")
        adapter.need(hashlib.sha256(path.read_bytes()).hexdigest() == digest, relative, "PINNED_HASH_MISMATCH")
    return hashlib.sha256(manifest.read_bytes()).hexdigest()


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        reader = csv.DictReader(src)
        header = reader.fieldnames or []
        rows = list(reader)
        adapter.need(header and len(header) == len(set(header))
                     and all(None not in row and None not in row.values() for row in rows), path.name, "INVALID_CSV")
        return rows


def write_table(out, name, rows):
    if not rows:
        return
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as dest:
        writer = csv.DictWriter(dest, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def scenario_keys(root):
    source = json.loads((root / HQ / "r61/scenario.json").read_text(encoding="utf-8"))
    adapter.need(source["authorization"] == "NOT_GRANTED", "scenario", "WRONG_AUTHORIZATION")
    keys = {(r["signal"], r["date"], r["security_id"]) for r in source["rows"]}
    adapter.need(len(keys) == len(source["rows"]) == 3, "scenario", "WRONG_SCENARIO_KEY_COUNT")
    return keys


def calendar_report(root):
    directory = root / R25
    windows, days, universe = (read(directory / "inputs" / f"{name}.csv") for name in ("windows", "sessions", "universe"))
    register = directory / "results/terra_b/final"
    coverage, events = (read(register / f"{name}.csv") for name in ("coverage", "events"))
    return dependency.analyze(windows, days, universe, coverage, events, scenario_keys(root), adapter)


def model_report():
    control_case = module("r67_case_for_sol_3", adapter.CASE_PATH)
    signatures, result, trace, flows = synthetic.exercise(control_case.Example(), adapter)
    errors = synthetic.payment_errors(trace, rules)
    return signatures, result, trace, flows, errors


def static_summary(daily, events, unresolved):
    strict = [r for r in unresolved if r["strict_e_possible"]]
    return dict(sessions=len(daily), coverage_keys=sum(r["known"] for r in daily), raw_events=len(events),
                no_source_row=sum(r["no_source_row"] for r in daily), supported=sum(r["supported"] for r in daily),
                unknown_cash=sum(r["unknown_cash"] for r in daily), unknown_basis=sum(r["unknown_basis"] for r in daily),
                unresolved_e_strict_if_reached=len(strict),
                unresolved_e_with_carried_exit=sum(r["e_possible_with_carried_exit"] for r in unresolved),
                unresolved_c=sum(r["c_possible"] for r in unresolved),
                first_possible_strict_key="/".join(strict[0][name] for name in ("signal", "date", "security_id")) if strict else "NONE",
                strict_possible_keys_match_scenarios={r["scenario_key"] for r in strict}
                == {r["scenario_key"] for r in unresolved if r["scenario_key"] != "NONE"})


def usd(micro):
    return f"{Decimal(micro) / synthetic.MICRO:.2f}".replace(".", ",")


def research_text(static, unresolved, trials, trace, flows, errors):
    first = next(r for r in unresolved if r["strict_e_possible"])
    pfe = next(r for r in unresolved if r["kind"] == "BASIS")
    dte = next(r for r in unresolved if r["symbol"] == "DTE")
    passage = [r for r in trials if r["model"] == "E"]
    periods = [f"| {r['origin']} | {r['security_id']} | {usd(r['new_right_micro'])} | {r['plan']} | "
               f"{r['model_first_spend_open'] if r['model_wait_sessions'] != 'UNKNOWN' else 'За границей'} | "
               f"{usd(r['paid_after_trade_micro'])} | {usd(r['focal_right_at_last_day_micro'])} |\n" for r in passage]
    ruled = next(r for r in trace if r["case"] == "2020-06-05" and r["assumed_sale"])
    additional = next(r for r in flows if (r["case"], r["model"], r["date"], r["action"]) ==
                      ("2020-06-05", "E", ruled["date"], "EARNED"))
    covered = f"{static['coverage_keys']:,}".replace(",", " ")
    absent = f"{static['no_source_row']:,}".replace(",", " ")
    omission, duplicate = errors[1], errors[3]
    return f"""# Когда неизвестные условия права влияют на контрольный счет

На календаре США 2020 года сверены {covered} сочетаний выпуска и сессии. Закрытый реестр содержит {static['raw_events']} события. У {static['supported']} поддержаны номинальная сумма и плановый срок. У {static['unknown_cash']} остаются вопросы суммы или срока, еще одно событие требует подтверждения единицы учета. Явная запись об отсутствии зарегистрированного события при полном покрытии относится к {absent} ключам. Она отличается от строки о событии с неизвестными условиями

## Граница зависимости от позиции

Денежный контроль C держит ноль акций, поэтому денежный вклад всех 14 спорных событий доказуемо равен нулю для этой книги. У E важен порядок операций. На первой сессии окна право определяется по прежней позиции до покупки и продажи. На следующей сессии продолжающегося строгого пути выход из неактивного выпуска уже завершен. Если обязательная продажа отвергнута, путь останавливается на закрытии с отказом. Нулевая зависимость на более позднюю дату условна на том, что счет до нее дошел по этому правилу

Именно поэтому из 14 пробелов потенциально затрагивают E три события при продолжающемся строгом пути, каждое с активным выпуском и неизвестным количеством. Первая такая дата - {first['date']}, {first['symbol']}. Все три ключа входят в согласованный список предположений. Для DTE от {dte['date']} дата обязательного выхода {dte['execution']} уже прошла. Для PFE от {pfe['date']} спорная единица учета была бы существенна при положительном остатке. Если допустить перенос старой позиции после отказа в обязательном выходе, потенциальными становятся все {static['unresolved_e_with_carried_exit']} пробелов. Это верхняя граница по календарю. Совместная достижимость остатков и реальные условия этих событий остаются неизвестными

Покупка в дату ex не создает права на эту выплату. Право, уже заработанное на старой позиции, сохраняется после ее продажи. Это различие важно для новой покупки на закрытии и для старого требования, срок которого наступает позже

## Вымышленный пример на одну акцию

| Дата права | Выпуск | Начисление, USD | Плановая дата | Первое открытие для расходования | Условно выплачено до границы, USD | Право на последней проверенной дате, USD |
| --- | --- | ---: | --- | --- | ---: | ---: |
{''.join(periods)}
На вымышленном счете право на 0,78 USD возникает 5 июня. При условной продаже 1 июля оно остается в требованиях. В дату продажи на прежнюю акцию возникает еще одно право на {usd(additional['amount_micro'])} USD с отдельной выплатой 6 июля. 13 июля при нулевом остатке акций 0,78 USD переходят из требований в кассу после сделок. В книге без акции три условные замены остаются непримененными

Если 13 июля оставить право и пропустить его выплату, сумма кассы и требований совпадет с эталоном при недостаче {usd(-omission['cash_deviation_micro'])} USD в кассе. Повторное зачисление завысит сумму кассы и требований на {usd(duplicate['focal_nav_deviation_micro'])} USD. Сверка проверяет закрытие требования и запись кассы по отдельности. Выплата 8 января лежит за пределами годового окна и на 30 декабря остается требованием. Модельный календарь указывает очередность операций. Реальное зачисление и расходуемость остаются неизвестными
"""


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    status = dict(revision=REVISION, static_status="UNKNOWN", synthetic_status="UNKNOWN", strict_gate="STOP",
                  new_run="NOT_GRANTED", controls_market_result="UNKNOWN", actual_payment="UNKNOWN",
                  actual_spendability="UNKNOWN", issues=[])
    try:
        adapter.need(root.resolve() == adapter.ROOT, "root", "REPOSITORY_ROOT_MISMATCH")
        status["input_manifest_sha256"] = pins(root)
    except rules.ContractError as err:
        status["issues"].append(dict(err.issue, part="INPUT"))
        status["verification_status"] = err.status
    else:
        results = {}
        for role, execute in (("static", lambda: calendar_report(root)), ("synthetic", model_report)):
            try:
                results[role] = execute()
                status[f"{role}_status"] = "OK"
            except rules.ContractError as err:
                status[f"{role}_status"] = err.status
                status["issues"].append(dict(err.issue, part=role.upper()))
        if "static" in results:
            daily, events, unknown = results["static"]
            for name, rows in (("actions", daily), ("dependency_events", events), ("unresolved", unknown)):
                write_table(out, name, rows)
            status["static"] = static_summary(daily, events, unknown)
        if "synthetic" in results:
            hashed, trials, trace, flows, errors = results["synthetic"]
            for name, rows in (("fixture_checks", hashed), ("synthetic_cases", trials), ("synthetic_trace", trace),
                               ("synthetic_same_issue_flows", flows), ("payment_errors", errors)):
                write_table(out, name, rows)
            status["synthetic"] = dict(verified_pairs=len(hashed), account_cases=len(trials), trace_rows=len(trace))
        if {"static", "synthetic"} <= results.keys():
            (out / "diploma.md").write_text(research_text(status["static"], unknown, trials, trace, flows, errors), encoding="utf-8")
    finally:
        (out / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return status


if __name__ == "__main__":
    status = run(Path(sys.argv[1]), Path(sys.argv[2]))
    if (status["static_status"], status["synthetic_status"]) != ("OK", "OK"):
        raise SystemExit(1)
