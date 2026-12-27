"""Изолированное закрытие и ценовая сетка R75 на вымышленных данных"""

import argparse
import csv
import json
import sys
from contextlib import contextmanager
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from tempfile import TemporaryDirectory

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from adapter import SOURCES, canonical_digest, process


BASE_SHA = "c775398b8cc80eb66cf5989ccf9cc7e0fdd14615"
PINNED = {
    "r59": "85da3150f6c46f362118f9058db46327850c1807e70b2efc1a7cc953fc384415",
    "r74": "1680e29471ee23cdc16071ddd5e8725e4d050ab6f7d4bac911d32743f70ed54c",
    "r58": "601cb1fb7a0a3bc8214ad9b8a887b6b20afd8270149b87e4d85d66d0afae121c",
}
SIGNAL = "2030-01-03"
DAY = "2030-01-04"
ISSUE = "SYNTHETIC_01"
CASES = (
    ("scaled_touch", "21/20", False, False),
    ("exec_unknown", "21/20", True, False),
    ("coincident_nonunit", "100001/100000", False, False),
    ("same_cents_original_tampered", "100001/100000", False, True),
)


def load_adapter(path, name):
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Не удалось загрузить {path}")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@contextmanager
def pinned_adapters(repo):
    """Загружает отдельные экземпляры трех зафиксированных программ"""
    with TemporaryDirectory(prefix="r75-sol4-") as temporary:
        copies = {}
        originals = {}
        for name, digest in PINNED.items():
            original = repo / f"research/hq_reviews/{name}/results/sol_4/adapter.py"
            source = original.read_bytes()
            if sha256(source).hexdigest() != digest:
                raise ValueError(f"Неверная версия {original}")
            copy = Path(temporary) / f"{name}.py"
            copy.write_bytes(source)
            originals[original] = source
            copies[copy] = source
        try:
            yield tuple(load_adapter(path, f"isolated_{path.stem}") for path in copies)
        finally:
            for path, source in (originals | copies).items():
                if path.read_bytes() != source:
                    raise RuntimeError(f"Байты исходника изменились {path}")


def fixture_row(known=True):
    return {
        "signal": SIGNAL, "date": DAY, "security_id": ISSUE,
        "source_rows": "1", "source_status": "conditional_nominal_vendor_close",
        "share_factor_from_anchor": "1", "cash_failure": "false", "basis_failure": "false",
        "unit": "USD", "unit_evidence": "synthetic_test",
        "admissible": "OK" if known else "UNKNOWN",
        "source_close_usd": "100.00" if known else "",
        "admissible_close_usd": "100.00" if known else "",
        "reason": "" if known else "SYNTHETIC_EXECUTION_PRICE_MISSING",
    }


def projection(r74, phase, nominal, scale):
    keys = {"phase": phase, "signal": SIGNAL, "date": DAY, "security_id": ISSUE}
    evidence: dict[str, str] = dict.fromkeys(("source_cents", "m0_cents", "m1_cents", "m2_cents"), "")
    if nominal is not None:
        evidence.update(source_cents=str(nominal), m0_cents=str(round(nominal * Fraction(scale))),
                        m1_cents=str(nominal), m2_cents=str(nominal))
    return r74.process({"op": "project", **keys, "nominal_cents": nominal, "scale": scale, "regime": "0",
                        "row": {**keys, **evidence, "status": "OK" if nominal is not None else "UNKNOWN"}})


def quote_request(r59, r74, scale, missing):
    raw = {"closes": [fixture_row()], "execution": [fixture_row(not missing)]}
    original_digest = canonical_digest(raw)
    request = {"op": "quote_map", "signal": SIGNAL, "date": DAY, "first": True, "projected": {}}
    for scope, phase in (("closes", "close"), ("execution", "execution")):
        admitted, nominal, _ = r59.prepare_quote_slice(raw, {ISSUE: {}}, scope, SIGNAL, DAY, False)
        if admitted != raw[scope]:
            raise RuntimeError("R59 изменил исходную строку")
        request[scope] = admitted
        project = projection(r74, phase, nominal.get(ISSUE), scale)
        if project["status"] == "OK":
            selected = {name: project[name] for name in ("nominal_cents", "cents")}
        elif project["status"] == "UNKNOWN" and ISSUE not in nominal:
            selected = None
        else:
            raise RuntimeError(f"R74 не подтвердил вымышленную проекцию {project}")
        request["projected"][scope] = {ISSUE: selected}
    if canonical_digest(raw) != original_digest:
        raise RuntimeError("Исходный слой изменился")
    return request


def close_request(request):
    start = 2_000_000_000
    account = {"model": "H", "date": SIGNAL, "cash_micro": start, "nav_micro": start,
               "stock": {}, "marks_cents": {}, "unsettled": [], "rights": []}
    orders = [{"security_id": ISSUE, "held": 0, "change": 2, "limit_cents": 10_500, "required_exit": False}]
    return {"op": "close", "model": "H", "signal": SIGNAL, "date": DAY, "days": [DAY],
            "account": account, "orders": orders, "settlement": [],
            **{name: deepcopy(request[name]) for name in SOURCES}}


def apply_to_close(r58, request, mappings):
    """Одна подстановка после штатной проверки в отдельном экземпляре R58"""
    ordinary = r58.close_cents
    checks = []

    def checked_price(row, key):
        scope = key.split("/", 1)[0]
        record = {"key": key, "status": None, "reason": "", "nominal_cents": None,
                  "cents": None, "expected_sha256": "", "actual_sha256": ""}
        checks.append(record)
        try:
            nominal = ordinary(row, key)
            record["nominal_cents"] = nominal
            selected = mappings.get(key)
            original_key = f"{scope}/{row['signal']}/{row['date']}/{row['security_id']}"
            if scope not in SOURCES or key != original_key or selected is None:
                raise r58.MarketIssue("STOP", key, "PRICE_MAPPING_KEY_CONFLICT")
            record["actual_sha256"] = canonical_digest(row)
            record["expected_sha256"] = selected["row_sha256"]
            if record["actual_sha256"] != record["expected_sha256"]:
                raise r58.MarketIssue("STOP", key, "SOURCE_ROW_HASH_CONFLICT")
            if nominal != selected["nominal_cents"]:
                raise r58.MarketIssue("STOP", key, "SOURCE_NOMINAL_CONFLICT")
            record.update(status="OK", cents=selected["cents"])
            return selected["cents"]
        except r58.MarketIssue as issue:
            record.update(status=issue.status, reason=issue.reason)
            raise

    r58.close_cents = checked_price
    try:
        return r58.process(request), checks
    finally:
        r58.close_cents = ordinary


def handoff(repo):
    rows, reads = [], []
    example = None
    with pinned_adapters(repo) as (r59, r74, r58):
        for name, scale, missing, tamper in CASES:
            request = quote_request(r59, r74, scale, missing)
            fingerprint = canonical_digest(request)
            response = process(request)
            if response["status"] != "OK":
                raise RuntimeError(f"Не приняты входы quote_map {response}")
            close = close_request(request)
            if tamper:
                # Другая запись тех же 100 USD проходит штатную числовую проверку R58
                close["execution"][0]["source_close_usd"] = "100.0"
            close_fingerprint = canonical_digest(close)
            result, checks = apply_to_close(r58, close, response["mappings"])
            if canonical_digest(request) != fingerprint or canonical_digest(close) != close_fingerprint:
                raise RuntimeError("Одна из программ изменила вымышленный вход")
            if example is None:
                example = {"request": request, "response": response}
            fill = next(iter(result.get("fills", [])), {})
            rows.append({
                "case": name, "scale": scale, "map_status": response["status"],
                "map_nulls": sum(value is None for value in response["mappings"].values()),
                "r58_status": result["status"], "reason": next(iter(result.get("issues", [])), {}).get("reason", ""),
                "mark_cents": result.get("prices_cents", {}).get(ISSUE), "execution_cents": fill.get("price_cents"),
                "filled_shares": fill.get("filled"), "fee_micro": fill.get("fee_micro"),
            })
            reads.extend({"case": name, **record} for record in checks)
    if example is None:
        raise RuntimeError("Нет примера для output/example.json")
    return example, rows, reads


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False, sort_keys=True) + "\n",
                    encoding="utf-8")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        output = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        output.writeheader()
        output.writerows(rows)


def generate(repo, target):
    from limit_grid import limit_grid
    from section import render

    example, rows, reads = handoff(repo)
    grid = limit_grid()
    target.mkdir(parents=True, exist_ok=True)
    write_json(target / "example.json", example)
    write_json(target / "summary.json", {
        "base_sha": BASE_SHA, "domain": "SYNTHETIC_ONLY", "inputs_sha256": PINNED,
        "strict": "STOP", "annual_slots": "NOT_GRANTED", "real_execution": "UNKNOWN",
        "observed_slippage": "UNKNOWN", "handoff": rows, "grid": grid["summary"],
    })
    tables = {"handoff.csv": rows, "reads.csv": reads, **grid["rows"]}
    for name, data in tables.items():
        write_csv(target / name, data)
    (target / "section.md").write_text(render(rows, grid), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    generate(args.repo.resolve(), args.output.resolve())


if __name__ == "__main__":
    main()
