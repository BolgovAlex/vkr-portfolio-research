"""R83 Astra. Проверка описей, статические срезы и независимые вымышленные пробы"""

from collections import Counter
from copy import deepcopy
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
SOURCE = "3ef03c929f25bba6b6d9b71f33d5ae7b8db5fbd5"
MANIFEST = "919f9c3eec9e8158aaa3ddbc028006b2e9bd29ac7f44f3a248bca65fe0fb0361"
REVIEWS = Path("research/hq_reviews")
YEARS = ("2019", "2021")
METHODS = {"H": "history", "B": "boosted_market"}


def require(test, key):
    if not test:
        raise ValueError(key)


def verify_inputs(root):
    manifest = (HERE/"inputs.sha256").read_bytes()
    require(sha256(manifest).hexdigest() == MANIFEST, "inputs.sha256")
    directory = root/REVIEWS/"r83"
    names = (directory/"astra-paths.txt").read_text().splitlines()
    files = [line.split("  ", 1) for line in manifest.decode().splitlines()]
    require(len(set(names)) == len(files) == 45 and {"/"+n for _, n in files} == set(names), "role paths")
    require(manifest.startswith((directory/"astra.sha256").read_bytes()), "role hashes")
    for pin, name in files:
        p = root/name
        require(p.resolve() == p and sha256(p.read_bytes()).hexdigest() == pin, name)


def unique(pairs):
    out = dict(pairs)
    require(len(out) == len(pairs), "duplicate JSON key")
    return out


def windows(root, year):
    with (root/REVIEWS/"r82/shared/schedule.csv").open(newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["year"] == year]
    require(len(rows) == 12 and [r["slot"] for r in rows] == list(map(str, range(1, 13))), year)
    require(all(a["end"] == b["signal"] for a, b in zip(rows, rows[1:])), year)
    return rows


def documents(root, year):
    name = root/REVIEWS/f"r81/shared/signals_{year}.json"
    return json.loads(name.read_bytes(), object_pairs_hook=unique)


def query_at(records, window, model) -> dict:
    signal = window["signal"]
    item = deepcopy(records[signal][METHODS[model]])
    return dict(year=window["year"], signal=signal, date=signal, schedule=window.copy(),
                active=item["forecast"]["ids"].copy(), model=model, snapshot=item)


def seals_source(root):
    # Разрешены только 48 точных связок. В коде нет будущих дат, кодов или наблюдений
    pins = set()
    for year in YEARS:
        data = documents(root, year)
        for w in windows(root, year):
            for m in METHODS:
                raw = json.dumps(query_at(data, w, m), ensure_ascii=False, sort_keys=True,
                                 separators=(",", ":"), allow_nan=False).encode("utf-8")
                pins.add(sha256(raw).hexdigest())
    require(len(pins) == 48, "unique dated queries")
    return ('"""Контрольные суммы полных снимков R83, восстанавливаются run.seals_source"""\n\n'
            'SEALED = frozenset({\n' + "".join(f'    "{s}",\n' for s in sorted(pins)) + '})\n')


def success(answer, q):
    require(answer == dict(status="OK", year=q["year"], signal=q["signal"], date=q["date"],
                           active=q["active"], payload=q["snapshot"]), (q["signal"], q["model"], answer.get("issues")))


def invalid_keys(q):
    # Только статическая часть. Изменяем копию запроса, никаких записей счета
    yield "other_year", dict(q, year=next(y for y in YEARS if y != q["year"]))
    yield "date", dict(q, date=q["schedule"]["next_session"])
    yield "slot", dict(q, schedule=dict(q["schedule"], slot="13"))
    yield "model", dict(q, model="B" if q["model"] == "H" else "H")
    yield "column_order", dict(q, active=list(reversed(q["active"])))
    sub = deepcopy(q)
    ids = sub["snapshot"]["forecast"]["ids"]
    ids[0], ids[1] = ids[1], ids[0]
    sub["active"] = ids.copy()
    yield "both_labels_swapped", sub
    for mode in ("separate", "once"):
        sub = deepcopy(q)
        sub["snapshot"]["matrix_sha256"][mode] = "0"*64
        yield mode, sub


def static(root):
    import feed

    require(seals_source(root).encode() == (HERE/"seals.py").read_bytes(), "seals")
    slices, isolation, failures = [], [], []
    for year in YEARS:
        rows, docs = windows(root, year), documents(root, year)
        require(sorted(docs) == [r["signal"] for r in rows], year)
        verified = {}
        for window in rows:
            signal = window["signal"]
            require(set(docs[signal]) == set(METHODS.values()), signal)
            for model, method in METHODS.items():
                query = query_at(docs, window, model)
                original = deepcopy(query)
                reply = feed.select(query)
                success(reply, original)
                require(query == original, "mutation")
                prefix = {s: {method: deepcopy(rec[method])} for s, rec in docs.items() if s <= signal}
                single = {signal: prefix[signal]}
                for part in (prefix, single):
                    require(feed.select(query_at(part, window, model)) == reply, (signal, model, "cut"))
                verified[signal, model] = feed.checksum(reply)
                key = dict(year=year, signal=signal, date=signal, stream=model)
                slices.append(dict(**key, active_sha256=feed.checksum(reply["active"]),
                                   payload_sha256=feed.checksum(reply["payload"])))
                payload = reply["payload"]
                isolation.append(dict(**key, next_session=window["next_session"], replaced=window["replaced"],
                                      last_train_exit=payload["forecast"]["last_train_exit"],
                                      **payload["matrix_sha256"], query_sha256=feed.checksum(query),
                                      removed_later=len(docs)-len(prefix), prefix=True, single=True))
                for label, bad in invalid_keys(query):
                    failure = feed.select(bad)
                    require(set(failure) == {"status", "issues"} and failure["status"] == "STOP"
                            and len(failure["issues"]) == 1, (signal, model, label))
                    failures.append(dict(**key, test=label, status=failure["status"], **failure["issues"][0]))
        # Обратный обход после всех отказов не наследует их состояние
        for w in reversed(rows):
            for model in reversed(METHODS):
                answer = feed.select(query_at(docs, w, model))
                require(feed.checksum(answer) == verified[w["signal"], model], "call order")
    require(len(slices) == 48 and len(failures) == 384, "slice count")
    return slices, isolation, failures


def csv_file(path, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def json_file(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False,
                               indent=2, sort_keys=True)+"\n", encoding="utf-8", newline="\n")


def training_data(root, year):
    src = root/REVIEWS/f"r82/shared/synthetic_{year}.json"
    data = json.loads(src.read_bytes(), object_pairs_hook=unique)
    require(data["label"] == "SYNTHETIC" and data["year"] == year, year)
    first, second = sorted(data["signals"])[:2]
    # Текущая ручная цель нужна только для отрицательной пробы verify
    return dict(year=year, label=data["label"], template=data["template"],
                signals={k: data["signals"][k] for k in (first, second)})


def summary(slices, isolation, errors, boundaries, plans, contrasts):
    changes = [r for r in contrasts if r["mode"] != "exact"]
    require(all(r["equal_simple"] and not r["equal_product"] and not r["equal_row_count"]
                for r in changes), "log example")
    require(all(r["coherent_minus_initial_log_bp"] == "0.000000000000000000" for r in contrasts),
            "coherent label")
    require(len({r["plan_sha256"] for r in plans}) == 16, "plans")
    return dict(protocol="US_TRANSFER_BUILD_3", role="astra", input_commit=SOURCE, inputs_sha256=MANIFEST,
                years=list(YEARS), correction_on_signal="2021-08-31", domain="US_DEVELOPMENT",
                static=dict(slices=len(slices), signals_per_year=12, streams=METHODS,
                            matched_matrices=2*len(isolation), all_prefixes=all(r["prefix"] for r in isolation),
                            only_one_snapshot=all(r["single"] for r in isolation), reversed_calls=True,
                            swapped_labels_rejected=sum(r["test"] == "both_labels_swapped"
                                                        and r["reason"] == "unbound window or document"
                                                        for r in errors),
                            stop_by_test=Counter(r["test"] for r in errors)),
                synthetic_only=dict(plans=len(plans), trials=len(boundaries),
                                    status=Counter(r["status"] for r in boundaries),
                                    verification=Counter(r["reason"] for r in boundaries if r["op"] == "verify"),
                                    log_bp_per_interval=contrasts[0]["wrong_minus_initial_log_bp"],
                                    coherent_log_bp_per_interval=contrasts[0]["coherent_minus_initial_log_bp"],
                                    proof="UNKNOWN", successful_verifications=0),
                market_access="NOT_GRANTED", market_operations=0, optimizer_commands=0,
                search_imports=0, actual_positions="UNKNOWN", last_common_session="UNKNOWN",
                annual_risk="UNKNOWN", strategy_order="UNKNOWN")


def main(root, dest):
    require(not dest.exists() or dest.is_dir() and not any(dest.iterdir()), "nonempty destination")
    verify_inputs(root)
    slices, isolation, errors = static(root)
    import practice
    import report

    boundaries, plans, contrasts = practice.exercise(training_data(root, year) for year in YEARS)
    require(not any(n.endswith(".search") for n in sys.modules if n.startswith(("_r66_astra_", "_r83_"))),
            "search import")
    stats = summary(slices, isolation, errors, boundaries, plans, contrasts)
    section = report.section(stats, plans, contrasts)
    dest.mkdir(parents=True, exist_ok=True)
    for name, rows in [("slices", slices), ("isolation", isolation), ("static_refusals", errors),
                       ("boundaries", boundaries), ("plans", plans), ("log_effect", contrasts)]:
        csv_file(dest/(name+".csv"), rows)
    json_file(dest/"summary.json", stats)
    (dest/"section.md").write_text(section.rstrip()+"\n", encoding="utf-8", newline="\n")
    lines = [sha256(p.read_bytes()).hexdigest()+"  "+p.name+"\n" for p in sorted(dest.iterdir())]
    (dest/"sha256.txt").write_text("".join(lines), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    try:
        main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
    except (ValueError, KeyError, TypeError, ArithmeticError, OSError, ImportError) as err:
        raise SystemExit(f"STOP {err}") from err
