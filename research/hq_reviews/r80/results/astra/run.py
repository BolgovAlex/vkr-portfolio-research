"""US_TRANSFER_36. Сопоставление прогнозов на выданных исходах, без сделок"""

from collections import Counter
import csv
from fractions import Fraction as Q
import hashlib
from itertools import product
import json
from math import isfinite
from pathlib import Path
import struct
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from score import Pair, basket, basket_floor, check, complete

BASE = "dd6d911ecf85171c9ecf8a95aac421a0e8282c8b"
MANIFEST = "fe65cf7e32b7140e579ffd133d66774147092780461a10dd63ced1ff80a18302"
YEARS = ("2019", "2020", "2021")
FIELDS = tuple(f"r{i:02}" for i in range(1, 17))
METHODS = ("history", "boosted_market")
OUTCOME_FIELDS = ("year signal ordinal security_id entry exit sessions entry_cents exit_cents "
                  "missing_interior bad_events rights_usd outcome status first_problem").split()
METRICS = ("issues", "basket")
STATUS = ("CONDITIONAL", "UNKNOWN", "NO_HORIZON")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(root):
    inventory = HERE/"inputs.sha256"
    check(digest(inventory) == MANIFEST, "версия описи")
    folder = root/"research/hq_reviews/r80"
    for manifest in (inventory, folder/"score.sha256"):
        for line in manifest.read_text(encoding="utf-8").splitlines():
            sha, name = line.split("  ", 1)
            check(digest(root/name) == sha, name)
    return folder


def read(path, fields):
    with path.open(encoding="utf-8", newline="") as stream:
        rows = csv.reader(stream)
        check(next(rows, []) == list(fields), path.name)
        return list(rows)


def parse_matrix(rows, key, expected):
    year, signal, method, mode = key
    check(len(rows) == 60, (key, "60 сценариев"))
    binary = hashlib.sha256()
    values = []
    for k, row in enumerate(rows, 1):
        check(len(row) == 20 and row[:4] == [signal, method, mode, str(k)], (key, k))
        try:
            r = tuple(map(float, row[4:]))
        except ValueError as exc:
            raise ValueError(f"STOP {key} {k} нечисло") from exc
        check(all(isfinite(x) and x >= -1 for x in r), (key, k, "доходность"))
        binary.update(struct.pack("<16d", *r))
        if mode == "separate":
            values.append(tuple(map(Q.from_float, r)))
    check(binary.hexdigest() == expected, (key, "binary64"))
    return tuple(values)


def forecasts(folder):
    old = folder.parent/"r79"
    shared = old/"shared"
    keys = [tuple(r) for r in read(old/"decision_dates.csv", ("year", "signal"))]
    check(keys == sorted(set(keys)) and Counter(y for y, t in keys) == {y: 12 for y in YEARS}, "сигналы")
    active = read(shared/"active.csv", ("year", "signal", "ordinal", "security_id", "replaced"))
    checks = read(shared/"matrices.csv", ("year", "signal", "method", "mode", "sha256"))
    check(len(active) == 576 and len(checks) == 144, "описи состава и матриц")
    fixed = {}
    for year in YEARS:
        raw = read(shared/f"returns_{year}.csv", ("signal", "method", "mode", "scenario", *FIELDS))
        check(len(raw) == 12*240, (year, "размер прогнозов"))
        for t, key in enumerate(k for k in keys if k[0] == year):
            offset = len(fixed)
            names = []
            for j, r in enumerate(active[16*offset:16*(offset+1)], 1):
                check(len(r) == 5 and r[:3] == [*key, str(j)] and r[3] and r[3] not in names
                      and r[4] == str(int(key == ("2021", "2021-08-31"))), (key, j, "состав"))
                names.append(r[3])
            matrices = {}
            for i, (method, mode) in enumerate(product(METHODS, ("once", "separate"))):
                ident = (*key, method, mode)
                stamp = checks[4*offset+i]
                check(stamp[:-1] == list(ident), (ident, "ключ матрицы"))
                start = 240*t+60*i
                parsed = parse_matrix(raw[start:start+60], ident, stamp[-1])
                if mode == "separate":
                    matrices[method] = parsed
            fixed[key] = (tuple(names), matrices)
    return fixed


def validate_outcome(r, key, last):
    check(len(r) == len(OUTCOME_FIELDS) and r[:4] == list(key), (key, "порядок исходов"))
    year, signal, *_ = key
    entry, exit_, sessions, start, end, gap, events, rights, y, status, problem = r[4:]
    if last:
        check(status == "NO_HORIZON" and not any(r[4:13]+r[14:]), (key, "нет горизонта"))
        return None
    check(signal < entry < exit_ <= year+"-12-31" and int(sessions) > 1, (key, "интервал"))
    check(int(start) > 0 and int(end) > 0, (key, "границы"))
    if status == "UNKNOWN":
        check(not y and not rights and entry < problem < exit_ and int(gap) > 0 and int(events) > 0,
              (key, "неполный путь"))
        return None
    check(status == "CONDITIONAL" and gap == events == "0" and not problem and y and rights,
          (key, "условный исход"))
    value = Q(y)
    check(value >= -1 and value == (int(end)-int(start)+100*Q(rights))/int(start), (key, "Y"))
    return value


def load(root):
    folder = verify(root)
    fixed = forecasts(folder)
    rows = read(folder/"outcomes.csv", OUTCOME_FIELDS)
    check(len(rows) == 576, "сетка исходов")
    cases = {}
    for t, (key, (names, matrices)) in enumerate(fixed.items()):
        group = rows[t*16:t*16+16]
        outcomes = [validate_outcome(r, (*key, str(j), code), t % 12 == 11)
                    for j, (r, code) in enumerate(zip(group, names), 1)]
        check(len({tuple(r[4:7]) for r in group}) == 1, (key, "горизонт"))
        cases[key] = (names, matrices, group, outcomes)
    check(Counter(r[13] for r in rows) == dict(zip(STATUS, (514, 14, 48))), "покрытие исходов")
    return cases


def mean(values):
    seq = list(values)
    check(seq, "пустая выборка")
    return sum(seq, Q(0))/len(seq)


def sign(x):
    return int(x > 0)-int(x < 0)


def scores(pair, y) -> dict:
    if y is None:
        h, b = pair.h.dispersion, pair.b.dispersion
        return dict(H_distance_bp=None, H_dispersion_bp=h, H_crps_bp=None,
                    B_distance_bp=None, B_dispersion_bp=b, B_crps_bp=None,
                    delta_distance_bp=None, delta_dispersion_bp=b-h,
                    delta_bp=None, delta_exact=None, sign=None)
    h, b, d = pair.evaluate(y)
    check(d.crps == b.crps-h.crps, "контраст")
    return dict(H_distance_bp=h.distance, H_dispersion_bp=h.dispersion, H_crps_bp=h.crps,
                B_distance_bp=b.distance, B_dispersion_bp=b.dispersion, B_crps_bp=b.crps,
                delta_distance_bp=d.distance, delta_dispersion_bp=d.dispersion,
                delta_bp=d.crps, delta_exact=str(d.crps), sign=sign(d.crps))


def average_scores(rows) -> dict:
    fields = [k for k in rows[0] if k.endswith("_bp")]
    avg = {k: mean(r[k] for r in rows) for k in fields}
    d = avg["delta_bp"]
    check(d == avg["B_crps_bp"]-avg["H_crps_bp"] ==
          avg["delta_distance_bp"]-avg["delta_dispersion_bp"], "средние слагаемые")
    return dict(**avg, delta_exact=str(d), sign=sign(d))


def envelopes(pair, left, meta, table):
    low, high, points = pair.envelope(left)
    for i, (y, d) in enumerate(points):
        table.append(dict(**meta, y_exact=str(y), delta_bp=d, delta_exact=str(d),
                          left=int(i == 0), tail=int(i == len(points)-1),
                          min_witness=int(y == low[0]), max_witness=int(y == high[0])))
    return low, high


def bounds(low, high):
    check(low <= high, "границы разности")
    status = "B_LOWER" if high < 0 else "H_LOWER" if low > 0 else (
        "TIE" if low == high == 0 else "UNKNOWN")
    return dict(lower_bp=low, upper_bp=high, lower_exact=str(low), upper_exact=str(high),
                strict_order=status)


def evaluate(key, case, out):
    names, matrices, group, outcomes = case
    year, signal = key
    entry, exit_ = group[0][4:6]
    missing = [j for j, v in enumerate(outcomes) if v is None]
    no_horizon = group[0][13] == "NO_HORIZON"
    label = "NO_HORIZON" if no_horizon else "UNKNOWN" if missing else "CONDITIONAL"
    meta = dict(year=year, signal=signal, entry=entry, exit=exit_)
    h, b = (matrices[m] for m in METHODS)
    pairs = [Pair(x, z) for x, z in zip(zip(*h), zip(*b))]
    joint = Pair(map(basket, h), map(basket, b))
    known, endpoints = [], []
    for j, (pair, y, row) in enumerate(zip(pairs, outcomes, group)):
        ident = dict(**meta, ordinal=j+1, security_id=names[j])
        sc = scores(pair, y)
        if y is not None:
            known.append(sc)
            endpoints.append(((y, sc["delta_bp"]),)*2)
        elif not no_horizon:
            endpoints.append(envelopes(pair, Q(-1), dict(**ident, metric="issues"), out["nodes"]))
        out["issues"].append(dict(**ident, status=row[13], first_problem=row[14],
                                  outcome=row[12], **sc))
    target = None if missing else basket(outcomes)
    basket_sc = scores(joint, target)
    out["baskets"].append(dict(**meta, status=label, known=len(known),
                               outcome="" if target is None else str(target), **basket_sc))
    if no_horizon:
        return
    issue_sc = average_scores(known)
    out["available"].append(dict(**meta, known=len(known), status=label, **issue_sc))
    if not missing:
        for metric, sc in zip(METRICS, (issue_sc, basket_sc)):
            out["common"].append(dict(**meta, metric=metric, **sc))
        joint_ends = ((target, basket_sc["delta_bp"]),)*2
    else:
        joint_ends = envelopes(joint, basket_floor(outcomes),
                               dict(**meta, ordinal="", security_id="", metric="basket"), out["nodes"])
    cross = {}
    for metric in METRICS:
        values = []
        for i, side in enumerate(("lower", "upper")):
            if metric == "issues":
                value = mean(ends[i][1] for ends in endpoints)
                filled = [ends[i][0] for ends in endpoints]
            else:
                y, value = joint_ends[i]
                filled = complete(outcomes, y) if missing else outcomes
            # На одном заполнении пересчитываем обе оценки, включая другую постановку
            attained = dict(issues=mean(p.evaluate(v)[2].crps for p, v in zip(pairs, filled)),
                            basket=joint.evaluate(basket(filled))[2].crps)
            check(attained[metric] == value, (key, "свидетель", metric))
            cross[metric+"_"+side] = attained
            values.append(value)
            for j in missing:
                out["witnesses"].append(dict(**meta, metric=metric, side=side, ordinal=j+1,
                                              security_id=names[j], assumed_y=str(filled[j]),
                                              basket_y=str(basket(filled)), date_delta_exact=str(value),
                                              date_delta_bp=value, status="HYPOTHETICAL"))
        out["dates"].append(dict(**meta, metric=metric, status=label, known=len(known),
                                 missing=len(missing), **bounds(*values)))
    return cross


def joint_examples(examples):
    rows = []
    for period in (*YEARS, "ALL"):
        subset = [r for (y, t), r in examples.items() if period in (y, "ALL")]
        for endpoint in sorted(subset[0]):
            issues, joint = (mean(r[endpoint][m] for r in subset) for m in METRICS)
            rows.append(dict(period=period, witness=endpoint, dates=len(subset), issues_bp=issues,
                             basket_bp=joint, issues_exact=str(issues), basket_exact=str(joint),
                             issues_sign=sign(issues), basket_sign=sign(joint)))
    return rows


def select(rows, period, metric):
    return [r for r in rows if r["metric"] == metric and period in ("ALL", r["year"])]


def leave_out(full, period, metric, unit, out):
    field = "signal" if unit == "date" else "year"
    before = mean(r["delta_bp"] for r in full)
    rows = []
    for label in sorted({r[field] for r in full}):
        rest = [r for r in full if r[field] != label]
        after = mean(r["delta_bp"] for r in rest)
        shift = after-before
        rows.append(dict(period=period, metric=metric, unit=unit, omitted=label, retained=len(rest),
                         initial_bp=before, remaining_bp=after, remaining_exact=str(after),
                         shift_bp=shift, shift_exact=str(shift), before_sign=sign(before),
                         after_sign=sign(after), changed=int(sign(after) != sign(before))))
    largest = max(rows, key=lambda r: abs(r["shift_bp"]))
    for r in rows:
        out["deletions"].append(dict(**r, largest=int(r is largest)))
    out["influence"].append(dict(**largest, min_remaining_bp=min(x["remaining_bp"] for x in rows),
                                max_remaining_bp=max(x["remaining_bp"] for x in rows),
                                sign_changes=sum(x["changed"] for x in rows), cases=len(rows)))


def summarize(out):
    for period in (*YEARS, "ALL"):
        for metric in METRICS:
            full = select(out["common"], period, metric)
            dates = select(out["dates"], period, metric)
            check(len(dates) == (33 if period == "ALL" else 11), (period, "горизонты"))
            out["groups"].append(dict(period=period, metric=metric, complete=len(full),
                                      B_lower=sum(r["sign"] < 0 for r in full),
                                      H_lower=sum(r["sign"] > 0 for r in full),
                                      ties=sum(r["sign"] == 0 for r in full),
                                      **average_scores(full)))
            out["bounds"].append(dict(period=period, metric=metric, dates=len(dates),
                                      complete=len(full), known_issues=sum(r["known"] for r in dates),
                                      missing_issues=sum(r["missing"] for r in dates),
                                      dates_B_lower=sum(r["upper_bp"] < 0 for r in dates),
                                      dates_H_lower=sum(r["lower_bp"] > 0 for r in dates),
                                      dates_include_zero=sum(r["lower_bp"] <= 0 <= r["upper_bp"] for r in dates),
                                      **bounds(mean(r["lower_bp"] for r in dates),
                                               mean(r["upper_bp"] for r in dates))))
            leave_out(full, period, metric, "date", out)
            if period == "ALL":
                leave_out(full, period, metric, "start", out)
        issues, baskets = (select(out["common"], period, m) for m in METRICS)
        for i, b in zip(issues, baskets, strict=True):
            check((i["year"], i["signal"]) == (b["year"], b["signal"]), "общие даты")
            if period == "ALL":
                out["paired"].append(dict(year=i["year"], signal=i["signal"],
                                          issues_bp=i["delta_bp"], basket_bp=b["delta_bp"],
                                          issues_sign=i["sign"], basket_sign=b["sign"],
                                          opposite=int(i["sign"]*b["sign"] < 0)))
    check(len(out["paired"]) == 21, "полные корзины")
    return dict(analysis="US_TRANSFER_36", group="score", role="astra", input_commit=BASE,
                input_manifest_sha256=MANIFEST, forecast_mode="separate", scenarios=60,
                units="bp per forecast interval", contrast="CRPS(boosted_market) - CRPS(history)",
                weights=dict(issue_mean="1/16", basket_issue="1/20", basket_cash="1/5",
                             scenario="1/60", date="equal within reported sample"),
                arithmetic="exact rational", missing_domain="[-1,+inf) per issue, shared by H and B",
                matrix_sha256_checked=144, ordered_pairs_per_forecast=3600,
                max_direct_ordered_gap_bp=0,
                conditional_crps_values=2*sum(r["status"] == "CONDITIONAL" for family in ("issues", "baskets")
                                              for r in out[family]),
                issues_by_status=Counter(r["status"] for r in out["issues"]),
                baskets_by_status=Counter(r["status"] for r in out["baskets"]),
                opposite_signs=[p["signal"] for p in out["paired"] if p["opposite"]],
                full_dates=out["groups"], sensitivity=out["influence"], all_dates=out["bounds"],
                joint_examples=[r for r in out["joint"] if r["period"] == "ALL"],
                distinct_nodes_and_left=len(out["nodes"]), witness_rows=len(out["witnesses"]),
                static_score="GRANTED", trading="STOP", historical_availability="UNKNOWN",
                realized_trading_result="UNKNOWN", orders=0, optimizations=0)


def analyze(cases):
    out: dict = {k: [] for k in ("issues", "baskets", "available", "common", "dates", "nodes",
                                 "witnesses", "deletions", "influence", "paired", "groups", "bounds")}
    examples = {}
    for key, case in cases.items():
        if (row := evaluate(key, case, out)) is not None:
            examples[key] = row
    out["joint"] = joint_examples(examples)
    out["summary"] = summarize(out)
    return out


def display(value):
    return format(value, ".15f") if isinstance(value, Q) else value


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: display(v) for k, v in row.items()})


def main(root, dest):
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise FileExistsError("нужен пустой или новый каталог")
    from report import section, figure
    result = analyze(load(root))
    summary = json.dumps(result["summary"], ensure_ascii=False, sort_keys=True,
                         default=display, allow_nan=False, indent=2)
    texts = [("summary.json", summary), ("section.md", section(result)), ("figure.svg", figure(result))]
    dest.mkdir(parents=True, exist_ok=True)
    for name, rows in result.items():
        if name == "summary":
            continue
        if name in ("issues", "nodes"):
            for year in YEARS:
                table(dest/f"{name}_{year}.csv", [r for r in rows if r["year"] == year])
        else:
            table(dest/f"{name}.csv", rows)
    for name, text in texts:
        (dest/name).write_text(text.rstrip()+"\n", encoding="utf-8", newline="\n")
    lines = [f"{digest(p)}  {p.name}\n" for p in sorted(dest.iterdir())]
    (dest/"sha256.txt").write_text("".join(lines), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    try:
        main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
    except (ValueError, OSError) as exc:
        msg = str(exc)
        raise SystemExit(msg if msg.startswith("STOP ") else "STOP "+msg) from exc
