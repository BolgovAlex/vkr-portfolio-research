"""Статическая классификация архива и доказательства на искусственных состояниях"""
import sys
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import adapter
import examples as ex

C = adapter.kernel.common
SOURCE = "b39739e74720a76465a966dc9273f1973b9159bd"
TASKS = Path("research/hq_reviews/r62/annual_record/record/nominal/tasks")
DATES = ("2019-12-31", "2020-01-31", "2020-02-28", "2020-03-31", "2020-04-30")


def digest(path):
    return C.digest(path.read_bytes())


def verify_inputs(root):
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        sha, name = line.split()
        C.require(digest(root / name) == sha, (name,), "input hash")
    adapter.check_program({})


def archive(root):
    """Только уже записанные типы координат, без расчета портфеля или перепроверки целей"""
    rows, signals, stop = [], [], {}
    for i, day in enumerate(DATES):
        for j, model in enumerate("HB" if i < 4 else "H"):
            command = 1 + 3*i + j
            path = root / TASKS / f"{command:02}-{model}-{day}"
            key = (model, day)
            out = path / "out"
            status = C.read_json(out / "status.json")
            for name in ("candidate.json", "proof.json"):
                C.require(digest(out / name) == status["files"][name], key, "archive binding")
            candidates = C.read_json(out / "candidate.json")
            proofs = C.read_json(out / "proof.json")
            final = command == 13
            C.require(status["key"] == list(key) and status["searches"] == len(candidates) == 4
                      and len(proofs) == status["proofs"] == (0 if final else 4)
                      and status["status"] == ("UNKNOWN" if final else "PASS"), key, "archive counts")
            faces = []
            label = {}
            for t, (mode, candidate, record) in enumerate(zip(C.MODES, candidates, status["representations"],
                                                               strict=True)):
                identity = key + mode
                face = candidate["face"]
                C.require(len(face) == 16 and (candidate["interp"], candidate["current"]) == mode
                          and record["key"] == list(identity), identity, "archive identity")
                counts = [face.count(lab) for lab in ("cap+", "cap-", "buy", "hold", "zero")]
                up, down, buy, hold, zero = counts
                C.require(sum(counts) == 16, identity, "unknown archive label")
                dimension = max(0, buy-1)
                if final:
                    C.require(record["reason"] == "unsupported structure" and record["status"] == "UNKNOWN"
                              and not candidate["residuals"] and "center" not in candidate
                              and status["errors"][t] == record, identity, "unexpected stop")
                else:
                    proof = proofs[t]
                    C.require(record["status"] == "PASS" and proof["face"] == face
                              and (proof["interp"], proof["current"]) == mode
                              and proof["dimension"] == dimension, identity, "archived certificate")
                category = ("eight_caps" if up + down == zero == 8 else
                            "mixed" if buy and down else "interior_no_reduction")
                label = dict(command=command, signal=day, model=model, cap_plus=up, cap_minus=down,
                             buy=buy, hold=hold, zero=zero, dimension=dimension, geometry=category,
                             status=record["status"], reason=record.get("reason", ""))
                rows.append(dict(**label, interpolation=mode[0], current=mode[1],
                                 face="|".join(face)))
                faces.append(face)
            C.require(len(set(map(tuple, faces))) == 1, key, "disagreement in archive")
            signals.append(dict(**label, representations=4, proofs=len(proofs)))
            if final:
                stop = stop_record(path, faces[0], status)
    C.require(bool(stop), ("archive",), "missing stop")
    return rows, signals, stop


def stop_record(path, labels, status):
    """Состав до решения и четыре причины отказа. Нет вызова математического ядра"""
    key = tuple(status["key"])
    source = C.read_json(path / "out/source.json")
    for name in ("input/state.csv", "input/holdings.csv"):
        C.require(source["inputs"][name] == digest(path / name), key, "state binding")
    holdings = C.issue_map(C.rows(path / "input/holdings.csv", C.HOLDINGS), key)
    states = list(C.rows(path / "input/state.csv", C.STATE))
    C.require(key == tuple(source["key"]) and len(states) == 1 and labels.count("cap-") == 1,
              key, "stop key")
    sid = source["ids"][labels.index("cap-")]
    previous = holdings[sid]
    nav = Q(states[0]["nav_usd"])
    value = int(previous["held_shares"]) * Q(previous["mark_usd"])
    return dict(status="UNKNOWN", issues=[{"key": "/".join(x["key"]), "reason": x["reason"]}
                                         for x in status["errors"]],
                scope="ARCHIVE_ONLY", previous=previous, nav_usd=str(nav), previous_value_usd=str(value),
                previous_share=str(value/nav), label="cap-", proofs=0, certified_target=None,
                boundary="before refinement", new_searches=0)


def witness_row(case, mode, proof):
    beta = [x[0] for x in proof["beta"] if x[0]]
    alpha = [x[0] for x in proof["alpha"] if x[0]]
    hold = [x for x in proof["hold_margin"] if x is not None]
    return dict(case=case, interpolation=mode[0], current=mode[1], matrix=proof["matrix_sha256"],
                rank=len(proof["rank_pivots"]), dimension=proof["dimension"], A=proof["A"], T=proof["T"],
                gross_min=proof["gross_min"], h_min=proof["h"][0], lambda_min=proof["lambda"][0],
                cap_margin=min(beta), zero_margin=min(alpha), hold_margin=min(hold) if hold else None,
                lip_upper=proof["lip_upper"], shift_upper=proof["shift_upper"],
                inclusion_slack=proof["inclusion_slack"], status="OK")


def artificial():
    comparison, evidence, targets, stages = [], [], [], []
    plans, witnesses = {}, {}
    for family, options in (("symmetric", (0, 1, 2, 4)), ("staged", (0, 1, 2))):
        for i in options:
            case = f"{family}_{i}"
            if family == "symmetric":
                details, proofs, lots = ex.certify_symmetric(i)
                comparison.append(dict(case=case, **details))
            else:
                plan, refusal, proofs, lots = ex.staged(i)
                plans[case] = plan
                stages.append(dict(case=case, scope="SYNTHETIC_ONLY", stage=plan["status"],
                                   files=len(plan["files"]), plan_sha256=plan["files"]["plan.json"],
                                   execution="NOT_RUN", verify_without_execution=refusal["status"],
                                   reason=refusal["issues"][0]["reason"], direct_certificate="OK"))
            for mode, proof in proofs.items():
                evidence.append(witness_row(case, mode, proof))
            witnesses[case] = [dict(interp=r["interp"], current=r["current"],
                                    face=r["face"], center=r["center"], inverse=r["inverse"],
                                    matrix_sha256=r["matrix_sha256"], proof_sha256=C.digest(C.encode(r)))
                               for r in proofs.values()]
            face = proofs[C.MODES[0]]["face"] + ["exit"]
            targets.extend(dict(case=case, face=label, **row) for label, row in zip(face, lots, strict=True))
    return comparison, evidence, targets, stages, plans, witnesses


def run(root, out) -> dict:
    import chapter
    verify_inputs(root)
    rows, signals, stopped = archive(root)
    cases, proofs, lots, stages, plans, witnesses = artificial()
    checks = dict(geometry_rows=len(rows), saved_certificates=sum(x["proofs"] for x in signals),
                  synthetic_cases=len(cases) + len(stages), synthetic_certificates=len(proofs),
                  synthetic_targets=len(lots), new_searches=0, numerical_refinements=0)
    status = dict(version="R63-astra-1", source_sha=SOURCE, status="OK", issues=[],
                  scope="STATIC_AND_SYNTHETIC_ONLY", inputs_sha256=digest(HERE / "inputs.sha256"),
                  program_sha256=digest(HERE / "program.sha256"), checks=checks,
                  stage="READY_FOR_REVIEW", verify="READY_FOR_REVIEW", future_command="NOT_RUN",
                  fifth_signal=stopped, annual=dict(status="STOP", permission="NOT_GRANTED",
                  issues=[dict(key="H/2020-04-30", reason="ATTEMPT_CLOSED")]),
                  strict=dict(status="STOP", issues=[dict(key="2020-03-02", reason="STRICT_STOP")]),
                  annual_risk="UNKNOWN", later_decisions="UNKNOWN")
    text = chapter.section(cases, stopped, signals)
    out.mkdir(parents=True)
    for name, records in (("archive", rows), ("signals", signals), ("synthetic", cases),
                          ("certificates", proofs), ("lots", lots), ("stages", stages)):
        (out / (name+".csv")).write_bytes(C.table(list(records[0]), records))
    (out / "synthetic_plans.json").write_bytes(C.encode(plans))
    (out / "synthetic_witnesses.json").write_bytes(C.encode(witnesses))
    (out / "summary.json").write_bytes(C.encode(status))
    (out / "section.md").write_text(text, encoding="utf-8")
    (out / "sha256.txt").write_text("".join(f"{digest(p)}  {p.name}\n" for p in sorted(out.iterdir())))
    return status


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT OUT")
    data = run(Path(sys.argv[1]), Path(sys.argv[2]))
    print(data["status"], data["checks"])
