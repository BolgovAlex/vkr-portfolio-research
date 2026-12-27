"""Подготовить разбор обязательных выходов по сохраненным журналам R77"""

import argparse
import csv
import gzip
import hashlib
import io
import json
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path
from typing import Any


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from analysis import common_exits, refusal_histories
from chapter import section
from positions import MODELS, REGIMES, check, read_path


BASE = "b212f4b1cd87c72b07c805b5fd9db9b253133f83"
HQ = Path("research/hq_reviews")
R77 = HQ / "r77"
RECORD = R77 / "m04/record"
SESSIONS = HQ / "r71/layout/sessions.csv"
EXITS = R77 / "m04/exits.csv"
PATHS = R77 / "m04/paths.csv"
MANIFEST, RISK, TOTALS = (RECORD / name for name in ("manifest.json", "risk.json", "totals.json"))
JOURNALS = {(regime, model): RECORD / f"{regime}_year_{model}.json.gz" for regime in REGIMES for model in MODELS}
INPUTS = (
    SESSIONS, HQ / "r74/M04_PROTOCOL.md", R77 / "HQ_REVIEW_R77.md", R77 / "CONTRACT.md", R77 / "m04/RESULT.md",
    EXITS, PATHS, MANIFEST, RISK, TOTALS, *JOURNALS.values(),
)


def load_bytes(root):
    try:
        manifest_text = (ROLE / "inputs.sha256").read_text(encoding="utf-8")
    except OSError as error:
        raise ValueError("Опись входов роли недоступна") from error
    entries = [line.split(maxsplit=1) for line in manifest_text.splitlines()]
    expected = {Path(key): digest for digest, key in entries}
    check(expected.keys() == set(INPUTS) and len(entries) == len(INPUTS), "Набор описи расходится с выдачей R77")
    values, hashes, issues = {}, {}, []
    for path in INPUTS:
        key = path.as_posix()
        try:
            data = (root / path).read_bytes()
        except FileNotFoundError:
            issues.append(dict(status="UNKNOWN", key=key, reason="Нет выданного входа"))
            continue
        except OSError:
            issues.append(dict(status="UNKNOWN", key=key, reason="Выданный вход недоступен для чтения"))
            continue
        sha = hashlib.sha256(data).hexdigest()
        if sha != expected[path]:
            issues.append(dict(status="STOP", key=key, reason="Расходится хеш выданного входа", observed=sha))
            continue
        values[path], hashes[key] = data, sha
    return values, hashes, issues


def match_manifest(values, hashes):
    manifest = json.loads(values[MANIFEST])
    for path in (*JOURNALS.values(), RISK, TOTALS):
        check(manifest.get(path.name) == hashes[path.as_posix()], f"Опись журнала расходится с выдачей {path.name}")


def rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8"))))


def paths_from_sources(values):
    calendar = [(row["signal"], row["date"]) for row in rows(values[SESSIONS])]
    check(len(calendar) == 252 and len({day for _, day in calendar}) == 252 and len({s for s, _ in calendar}) == 12,
          "Не совпала календарная граница опыта")
    year_rows = [row for row in rows(values[PATHS]) if row["stage"] == "year"]
    selected = {(row["regime"], row["model"]): row for row in year_rows}
    check(len(selected) == len(year_rows) and selected.keys() == JOURNALS.keys(), "Не совпал состав годовых путей")
    result = {}
    for key, path in JOURNALS.items():
        record = json.loads(gzip.decompress(values[path]))
        result[key] = read_path(*key, record, selected[key], calendar)
    return result, selected


def path_summary(paths, selected, stored_risk):
    outcome_rows, risk = [], {}
    for (regime, model), path in paths.items():
        outcome_rows.append(dict(regime=regime, model=model, transitions=path.transitions,
                                 last_verified=path.last, last_nav_micro=path.last_nav, terminal_micro=path.terminal,
                                 year_status="COMPLETE" if path.terminal is not None else "UNKNOWN",
                                 stop_reason=path.reason,
                                 continuation="STOP" if path.terminal is None else None))
    for model in MODELS:
        known, missing = Fraction(), Fraction()
        for regime in REGIMES:
            weight = Fraction(selected[regime, model]["weight"])
            if paths[regime, model].terminal is not None:
                known += weight
            else:
                missing += weight
        original = stored_risk["books"][model]
        check(known + missing == 1 and missing == Fraction(original["missing_mass"]), f"Расходится масса режимов {model}")
        risk[model] = dict(complete_mass=str(known), missing_mass=str(missing), verdict=original["verdict"],
                           var95_micro=original["var95_micro"], es95_micro=original["es95_micro"])
    return outcome_rows, risk


def measure(values) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    paths, selected = paths_from_sources(values)
    common, details = common_exits(paths)
    histories, comparisons = refusal_histories(paths, rows(values[EXITS]), details)
    outcomes, risk = path_summary(paths, selected, json.loads(values[RISK]))
    usage = json.loads(values[TOTALS])["usage"]
    refused = dict(Counter("".join(row["refused_models"]) for row in comparisons))
    last_stop = [row for row in outcomes if row["continuation"] == "STOP"]
    april_rows = [row for row in comparisons if row["regime"] == "2"]
    check(len(april_rows) == 1, "Не совпала выданная апрельская остановка в режиме 2")
    april = april_rows[0]
    summary = dict(
        status="OK", base=BASE, scope="SAVED_M04_US_DEVELOPMENT",
        units=dict(money="micro USD", price="cent USD", position_weight="bp of own NAV", quantities="shares"),
        budget=dict(commands=sum(item["reserved"] for item in usage.values()),
                    unused=sum(item["unused"] for item in usage.values()), new_commands=0),
        paths=outcomes, annual_risk=risk, local_stops=len(last_stop),
        complete_paths=len(outcomes) - len(last_stop),
        common_last_all=min(row["last_verified"] for row in outcomes),
        common_by_regime=common, refused_position_count=len(histories), refused_key_count=len(comparisons),
        refused_keys_by_models=refused,
        refused_keys=[{key: row[key] for key in ("regime", "signal", "date", "security_id", "refused_models")}
                      for row in comparisons],
        april=april,
    )
    return summary, histories, dict(stops=comparisons, common_mandatory_keys=details)


def build(root: Path) -> dict[str, Any]:
    try:
        values, hashes, issues = load_bytes(root)
        if issues:
            status = "STOP" if any(item["status"] == "STOP" for item in issues) else "UNKNOWN"
            return {"summary.json": dict(status=status, base=BASE, inputs_sha256=hashes, issues=issues)}
        match_manifest(values, hashes)
        summary, histories, comparison = measure(values)
    except (KeyError, TypeError, ValueError, OSError, EOFError) as error:
        return {"summary.json": dict(status="STOP", base=BASE, reason=str(error))}
    summary["inputs_sha256"] = hashes
    return {"summary.json": summary, "histories.json": histories, "comparison.json": comparison,
            "section.md": section(summary, histories, comparison["stops"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    files = build(args.root)
    args.output.mkdir(parents=True, exist_ok=False)
    for name, value in files.items():
        body = value if name.endswith(".md") else json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        (args.output / name).write_text(body, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
