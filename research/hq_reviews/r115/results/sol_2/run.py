"""Разбор публичных дат и условных прав R115 по каждой серии."""

import argparse
from collections import defaultdict
import csv
from fractions import Fraction
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path


ROLE = Path(__file__).resolve().parent
TASK = Path("research/hq_reviews/r115")
BASE = "26d2e8be7272e1c9227458281e79719c875ef794"
TERMS_COLUMNS = (
    "event_id", "series", "issue", "effective", "kind", "branch", "source_line",
    "signal", "gap", "cash", "successor", "ratio", "special", "record", "announced_payment", "note",
)
RECORD_CASE = "GAP|CMX-200703|2007-03-22|CONVERSION"
GM_CASE = "GAP|MTLQQ-201103|2009-06-02|VENUE"
REEBOK_CASE = "TERMS|CUSIP.758110100|2006-01-31|CONVERSION"
SEARS_CASE = "TERMS|CUSIP.812387108|2005-03-24|CONVERSION"


def load(name):
    spec = spec_from_file_location(name, ROLE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_terms(path, api):
    events = defaultdict(list)
    identities = set()
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if tuple(reader.fieldnames or ()) != TERMS_COLUMNS:
            raise ValueError("STOP заголовок terms")
        for line, row in enumerate(reader, 2):
            if None in row or None in row.values():
                raise ValueError(f"STOP число полей terms в строке {line}")
            event = api._event_id(row)
            values = (row["series"], row["issue"], api._date(row["effective"]), row["kind"])
            if not "1997-01-01" <= values[2] <= "2021-12-31":
                raise ValueError(f"STOP дата действия вне допуска в строке {line}")
            if values[0] not in api.SERIES or not values[1] or values[3] not in api.KINDS or "|".join(values) != event:
                raise ValueError(f"STOP ключ terms в строке {line}")
            for field in ("signal", "gap", "record"):
                if row[field]:
                    api._date(row[field])
            branch = (event, row["branch"])
            if not row["branch"] or branch in identities:
                raise ValueError(f"STOP повтор или пустая ветвь в строке {line}")
            identities.add(branch)
            events[event].append(row)
    return events


def _stage(observed_date, effective):
    if not observed_date:
        return None
    if observed_date < effective:
        return "BEFORE"
    if observed_date == effective:
        return "UNORDERED"
    return "AFTER"


def _conditional(row, observed_date, api):
    stage = _stage(observed_date, row["effective"])
    return None if stage is None else api.transition(row, 1, stage, True, set())["action"]


def _unit_state(row):
    return {"series": row["series"], "issue": row["issue"], "old": 1, "free_cash": None,
            "rights": {}, "seen": set()}


def branch_table(events, api):
    rows = []
    for event, branches in events.items():
        for row in branches:
            conditional = api.transition(row, 1, "AFTER", True, set())
            rights = api.branch_rights(row, 1)
            record, special = api._special_terms(row)
            rows.append(dict(
                series=row["series"], event_id=event, issue=row["issue"], branch=row["branch"],
                effective=row["effective"], after_if_applicable=conditional["action"], free_delta=conditional["free_delta"],
                exchange_cash_per_old_usd=rights["exchange_cash"], successor=rights["successor"],
                successor_shares_per_old=rights["shares"], whole_per_old=rights["whole"],
                fraction_per_old=rights["fraction"],
                record=record, special_kind="SEPARATE" if record is not None or special is not None else "NONE",
                special_cash_per_record_share_usd=special,
            ))
    return rows


def event_table(events, api):
    rows = []
    for event, branches in events.items():
        row = branches[0]
        if any((item["signal"], item["gap"]) != (row["signal"], row["gap"]) for item in branches):
            raise ValueError("STOP разные границы сигнала или пропуска у ветвей")
        no_choice = api.apply_event(_unit_state(row), branches, stage="AFTER", eligible=True)
        actual = api.transition(row, None, "AFTER", None, set())
        rows.append(dict(
            series=row["series"], event_id=event, issue=row["issue"], kind=row["kind"],
            effective=row["effective"], branches=len(branches), signal=row["signal"] or None,
            signal_stage=_stage(row["signal"], row["effective"]), action_at_signal_if_applicable=_conditional(row, row["signal"], api),
            gap=row["gap"] or None, gap_stage=_stage(row["gap"], row["effective"]),
            action_at_gap_if_applicable=_conditional(row, row["gap"], api),
            after_if_branch_confirmed=api.transition(row, 1, "AFTER", True, set())["action"],
            after_without_election=no_choice["action"], reason_without_election=no_choice["reason"],
            alternatives_kept=len(no_choice["state"]["rights"].get(event, {}).get("alternatives", {})),
            actual_after=actual["action"], actual_reason=actual["reason"], free_delta=actual["free_delta"],
        ))
    return rows


def _groups(events, branches, api):
    result = {}
    for series in api.SERIES:
        selected = [row for row in events if row["series"] == series]
        terms = [row for row in branches if row["series"] == series]
        convertible = [row for row in terms if row["after_if_applicable"] == "REPLACE"]
        exact_pairs = sum(row["exchange_cash_per_old_usd"] is not None and row["successor_shares_per_old"] is not None
                          for row in convertible)
        result[series] = dict(
            events=len(selected), branches=len(terms), conditional_conversion_events=sum(
                row["after_if_branch_confirmed"] == "REPLACE" for row in selected),
            venue_only_events=sum(row["kind"] == "VENUE" for row in selected),
            conversion_branches=len(convertible), complete_exchange_pairs=exact_pairs,
            partial_exchange_pairs=len(convertible) - exact_pairs,
            requires_election=sum(row["reason_without_election"] == "ELECTION_UNKNOWN" for row in selected),
            conditional_replace_with_applicability_and_no_explicit_election=sum(
                row["after_without_election"] == "REPLACE" for row in selected),
            actual_pending_events=sum(row["actual_after"] == "PENDING" for row in selected),
            signal_unordered=sum(row["signal_stage"] == "UNORDERED" for row in selected),
        )
    return result


def _focus(raw, events, branches, api):
    decisions = {row["event_id"]: row for row in events}
    terms = defaultdict(list)
    for row in branches:
        terms[row["event_id"]].append(row)
    cmx = raw[RECORD_CASE][0]
    record = cmx["record"]
    record_action = api.apply_special(_unit_state(cmx), cmx, 1, stage="AFTER", eligible=True)
    by_record_share = record_action["state"]["rights"][RECORD_CASE]["special"]["cash"]
    return {
        "cmx": dict(record=record, effective=cmx["effective"],
                    old_at_record=api.transition(cmx, 1, _stage(record, cmx["effective"]), True, set())["action"],
                    special_per_record_share_usd=by_record_share, exchange=terms[RECORD_CASE][0]),
        "gm": decisions[GM_CASE],
        "reebok": dict(decision=decisions[REEBOK_CASE], exchange=terms[REEBOK_CASE][0]),
        "sears": dict(decision=decisions[SEARS_CASE], alternatives=terms[SEARS_CASE]),
    }


def calculate(repo):
    api = load("api")
    root = repo / TASK
    raw = read_terms(root / "shared/terms.csv", api)
    branches = branch_table(raw, api)
    events = event_table(raw, api)
    summary = dict(
        revision=BASE, scope="US_PUBLIC_TERMS", python="CPython 3.13",
        input_manifest_sha256=sha256((root / "sol_2.sha256").read_bytes()).hexdigest(),
        units=dict(exchange_cash="USD per old share", successor="shares per old share", special="USD per record share"),
        market_admission="STOP", historical_account="UNKNOWN", actual_delivery="UNKNOWN", actual_payment="UNKNOWN",
        available_cash_delta_from_terms=0,
        series=_groups(events, branches, api),
        focus=_focus(raw, events, branches, api),
    )
    return {"events": events, "branches": branches}, summary


def _disk(value):
    if value is None:
        return "UNKNOWN"
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, dict):
        return {key: _disk(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_disk(item) for item in value]
    return value


def build(repo, output):
    tables, summary = calculate(repo)
    section = load("section")
    output.mkdir(parents=True)
    for name, rows in tables.items():
        with (output / f"{name}.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(_disk(rows))
    encoded = json.dumps(_disk(summary), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    (output / "summary.json").write_text(encoded, encoding="utf-8")
    (output / "section.md").write_text(section.render(summary), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.repo, args.output)
