"""Выпуск и применение исправлений R120 без сети"""

import csv
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

BASE = "9a3d163790ccc64867dcaa8fc1494f3c75e6b302"
MANIFEST = "833d7568d6fc9a40247a795ddde60942d5dab91a44750d6648cc3752a6607116"
FACTS = "1a9d957239d4cf697234bd0feb844a77fb40d848bbd589b88269c743e597c9ad"
ROOT = Path("research/hq_reviews/r120")
HERE = Path(__file__).resolve().parent


def local(name):
    spec = importlib.util.spec_from_file_location(name, HERE/(name+".py"))
    if not spec or not spec.loader:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


api = local("api")


def verify(data, expected):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Изменены данные или основания R120")
    return data


def inputs(root):
    manifest = verify((root/ROOT/"astra.sha256").read_bytes(), MANIFEST)
    hashes = {path: h for h, path in (line.split() for line in manifest.decode().splitlines())}

    def rows(name):
        key = ROOT/"shared"/(name+".csv")
        data = verify((root/key).read_bytes(), hashes[key.as_posix()])
        return list(csv.DictReader(data.decode("utf-8").splitlines()))

    return rows("conversions"), rows("bounds"), rows("cutoffs"), rows("links")


def case_sources(event, documents):
    for group, field in (("ID", "identity"), ("TERMS", "terms")):
        for ref in event[field]:
            yield dict(evidence_id=f"R120_{event['issue']}_{group}",
                       case_id=api.case_id(event), **documents[ref], sha256=api.UNKNOWN)


def compile_all(raw, tables):
    facts = json.loads(verify(raw, FACTS))
    terms, bounds, cutoffs, links = tables
    term_map, bound_map, prior = [api.unique(rows, ("event_id",))
                                  for rows in (terms, bounds, cutoffs)]
    patches, sources, decisions, open_rows, log = [], [], [], [], []
    docs = facts["documents"]
    for ticker, event in facts["events"].items():
        key = api.case_id(event)
        if (key,) not in term_map or (key,) not in bound_map:
            raise ValueError(f"Нет строки {key}")
        term, bound = term_map[key,], bound_map[key,]
        if ticker in ("AGC", "HET"):
            saved = prior.get((key,), {})
            if (saved.get("economic_inactive_from_session") != event["first_proven"]
                    or saved.get("merger_effective_date") != event["effective"]
                    or saved.get("gap_start") != event["effective"]):
                raise ValueError("Конфликт прежней границы")
        items = api.compile_case(event, term, bound)
        applied = api.checked_terms(event, term, bound, items)
        patches.extend(items)
        sources.extend(case_sources(event, docs))
        decisions.append(dict(
            case_id=key, old_class=event["old_class"], old_cusip=applied["old_cusip"],
            successor_class=event.get("successor_class", "NOT_APPLICABLE"),
            successor_cusip=applied.get("successor_cusip", "NOT_APPLICABLE"),
            basis=event["basis"], trigger=event["trigger"], effective=event["effective"],
            effective_time=api.UNKNOWN, replaced_by_gap_open=api.UNKNOWN,
            economic_from=applied["economic_from"], required_timing_record=event["needed"],
            required_fraction_inputs=event["pricing"]))
        for day in (term["gap"], applied["economic_from"]):
            snap = api.opening(applied, event["effective"], day, 1)
            open_rows.append(dict(case_id=key, scope="RETROSPECTIVE", basis="PER_ONE_ELIGIBLE_SHARE",
                                  **snap))

        attempt = facts["attempt"]
        initial = attempt["url"] if ticker == "AGC" else docs[ticker[0]+"1"]["url"]
        if not any(row["issue"] == term["issue"] and row["url"] == initial for row in links):
            raise ValueError("Исходный адрес не соответствует выпуску")
        if ticker == "AGC":
            log.append(dict(case_id=key, kind="DOCUMENT", target=initial, status=attempt["status"],
                            detail=attempt["result"]))
        for i in range(1, 4):
            search = facts["searches"][ticker[0]+"S"+str(i)]
            log.append(dict(case_id=key, kind="SEARCH", target=search["query"],
                            status="LOCATOR_ONLY", detail=search["result"]))
        for ref in sorted(set(event["identity"] + event["terms"])):
            log.append(dict(case_id=key, kind="DOCUMENT", target=docs[ref]["url"],
                            status="READ", detail=ref))
        log.append(dict(case_id=key, kind="GAP_OPEN", target=term["gap"], status=api.UNKNOWN,
                        detail=event["needed"]))
    api.unique(patches, ("case_id", "field"))
    api.unique(sources, ("case_id", "evidence_id", "url"))
    if {(r["case_id"], r["evidence_id"]) for r in patches} != {
            (r["case_id"], r["evidence_id"]) for r in sources}:
        raise ValueError("Не совпали основания и исправления")
    return dict(patches=patches, sources=sources, decisions=decisions, openings=open_rows, search=log)


def emit(output, data):
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in data.items():
        with (output/(name+".csv")).open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow({k: api.UNKNOWN if v is None else v for k, v in row.items()})
    summary = dict(
        role="astra", revision=BASE, manifest_sha256=MANIFEST, facts_sha256=FACTS,
        documents=len({r["url"] for r in data["sources"]}),
        searches=sum(r["kind"] == "SEARCH" for r in data["search"]),
        scope="RETROSPECTIVE", known_by_signal=api.UNKNOWN,
        documented_changes=[dict(case_id=r["case_id"], field=r["field"], new=r["new"])
                            for r in data["patches"] if r["new"] != r["old"]],
        retained_boundaries={r["case_id"]: r["economic_from"] for r in data["decisions"]},
        gap_open="STOP", intraday_effective_time=api.UNKNOWN,
        actual_cash_credit=api.UNKNOWN, actual_delivery=api.UNKNOWN, market_runs=0)
    (output/"summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True,
                                                 ensure_ascii=False)+"\n", encoding="utf-8")
    (output/"section.md").write_text(local("chapter").render(data), encoding="utf-8")


if __name__ == "__main__":
    emit(Path(sys.argv[2]), compile_all((HERE/"facts.json").read_bytes(), inputs(Path(sys.argv[1]))))
