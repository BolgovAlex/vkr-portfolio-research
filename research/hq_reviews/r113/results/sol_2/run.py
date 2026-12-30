"""Два связанных перехода H и один переход отдельного счета TEST."""

import argparse
import csv
import gzip
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path


ROLE = Path(__file__).resolve().parent
TASK = Path("research/hq_reviews/r113")
BASE = "3459660cb51494863ab2e47e34324144c61f16c9"


def load(name, directory=ROLE):
    spec = spec_from_file_location(name, directory / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def empty_state():
    return dict(step=71, cash=100_000_000_000, old={}, marks={}, claims={})


def alternate_state(app) -> dict:
    t = 302
    signal = app._engine().tape.signal(t)
    key = "T002"
    if key in signal["active"]:
        raise ValueError(f"STOP {key} входит в действующий список на шаге {t}")
    return dict(step=t - 1, cash=25_000_000_000, old={key: 4},
                marks={key: signal["marks"][key]}, claims={"301/D/T002": 12_500_000})


def _reference(path, fields):
    result = {}
    with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
        for record in csv.DictReader(stream):
            if record["model"] == "H" and record["budget"] == "1" and record["step"] in ("72", "73"):
                key = tuple(record[field] for field in fields)
                if key in result:
                    raise ValueError(f"STOP повтор в эталоне {path.name} {key}")
                result[key] = record
    return result


def _check_exact(reference, records, fields, name):
    observed = {}
    for record in records:
        raw = {field: str(value) if value is not None else "" for field, value in record.items()}
        key = tuple(raw[field] for field in fields)
        if key in observed:
            raise ValueError(f"STOP повтор в расчете {name} {key}")
        observed[key] = raw
    if set(reference) != set(observed):
        raise ValueError(f"STOP разные ключи {name}")
    for key, actual in observed.items():
        expected = reference[key]
        if actual != expected:
            difference = next(field for field in sorted(actual.keys() | expected.keys())
                              if actual.get(field) != expected.get(field))
            raise ValueError(f"STOP сверка {name} {key} {difference}")
    return len(observed)


def check_standard(repo, plan, first, second):
    if plan != {key: first[key] for key in plan}:
        raise ValueError("STOP план изменился при явном открытии исхода")
    if second["nav_before"] != first["ledger"]["nav_after"]:
        raise ValueError("STOP не перенесен NAV")
    if second["opening"] != first["next_state"]["cash"] + sum(first["next_state"]["claims"].values()):
        raise ValueError("STOP не перенесены деньги и требования")
    shared = repo / TASK / "shared"
    ledger = _reference(shared / "ledger.csv.gz", ("step",))
    orders = _reference(shared / "orders.csv.gz", ("step", "key"))
    return dict(
        ledger_rows=_check_exact(ledger, [first["ledger"], second["ledger"]], ("step",), "ledger"),
        order_rows=_check_exact(orders, [*first["orders"], *second["orders"]], ("step", "key"), "orders"),
    )


def transition_row(case, answer):
    ledger, orders = answer["ledger"], answer["orders"]
    return dict(
        case=case, step=answer["t"], model=answer["model"], action=answer["action"], gate=ledger["gate"],
        nav_before=answer["nav_before"], opening=answer["opening"],
        claims_released=answer["explanation"]["claims_released"],
        initial_reserve=ledger["initial_reserve"], conditional_reserve=ledger["conditional_reserve"],
        reserve=ledger["reserve"], orders=ledger["orders"], fills=ledger["fills"],
        bought_shares=sum(row["filled"] for row in orders if row["filled"] > 0),
        sold_shares=-sum(row["filled"] for row in orders if row["filled"] < 0),
        paid=ledger["paid"], sales=ledger["sales"], earned=ledger["earned"],
        cash=ledger["cash"], claims=ledger["claims"], nav_after=ledger["nav_after"],
    )


def calculate(repo):
    app = load("app")
    saved = empty_state()
    plan = app.decide(72, "H", saved)
    first = app.decide(72, "H", saved, execute=True)
    second = app.decide(73, "H", first["next_state"], execute=True)
    verified = check_standard(repo, plan, first, second)

    custom = alternate_state(app)
    alternative = app.decide(302, "H", custom, execute=True)
    t002 = next(row for row in alternative["orders"] if row["key"] == "T002")
    after = alternative["next_state"]
    if t002["active"] or t002["filled"] != -custom["old"]["T002"] or t002["after"] != 0:
        raise ValueError("STOP пример не подтвердил выход T002")
    if after["claims"].get("302/S/T002") != t002["sale"] or "301/D/T002" in after["claims"]:
        raise ValueError("STOP не разделены прошлое право и новое требование")

    rows = [transition_row(case, result) for case, result in
            (("STANDARD", first), ("STANDARD", second), ("ALTERNATIVE", alternative))]
    notes = dict(
        revision=BASE, scope="SYNTHETIC_ONLY", python="CPython 3.13",
        input_manifest_sha256=sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest(),
        units=dict(money="micro_usd", mark="cent", shares="integer", score="bp", guarantee="10x_micro_usd"),
        market_admission="STOP", market_result="UNKNOWN", test_transition_examples=3, checks=verified,
        transitions=rows, first_selected=plan["selected"],
        first_cut=next(row for row in first["orders"] if row["key"] == "T322"),
        second_blocked=next(row for row in second["orders"] if row["key"] == "T322"),
        second_revaluation=second["ledger"]["revaluation"],
        alternative=dict(
            input=custom, t002=t002, next_state=after,
            rejected_purchases=[row["key"] for row in alternative["orders"] if row["sent"] > 0 and not row["filled"]],
            first_price_rejection=next(row for row in alternative["orders"] if row["sent"] > 0 and not row["filled"]),
        ),
    )
    views = dict(plan=plan, after=first, next=second, alternative_state=custom, alternative_after=alternative)
    return rows, notes, views


def build(repo, output):
    rows, summary, views = calculate(repo)
    section = load("section")
    output.mkdir(parents=True)
    for name, value in {"summary": summary, **views}.items():
        encoded = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=name == "summary") + "\n"
        (output / f"{name}.json").write_text(encoded, encoding="utf-8")
    path = output / "transitions.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (output / "section.md").write_text(section.render(summary), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.repo, args.output)
