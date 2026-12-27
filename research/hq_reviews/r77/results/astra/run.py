"""R77 Astra. Годовой риск при остановках, без восстановления счетов"""

from collections import Counter
import csv
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as Q
import gzip
import hashlib
from itertools import permutations, product
import json
from pathlib import Path
import sys

BASE = "b212f4b1cd87c72b07c805b5fd9db9b253133f83"
HERE = Path(__file__).resolve().parent
INVENTORY = "7f7284afa20df9db35044988134b37922d16a3c04b43ba8f62164a2ec4eac1bd"
R77 = Path("research/hq_reviews/r77")
START, USD = 100_000_000_000, 1_000_000
MODELS, COUNTS = "BHM", (1, 4, 4)
PAIRS = ("B-M", "H-M", "B-H")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def mass(n):
    return str(Q(n, 9))


def inventory(root):
    own = HERE/"inputs.sha256"
    require(digest(own) == INVENTORY, "повреждена опись роли")
    for path in (own, root/R77/"role.sha256"):
        for line in path.read_text(encoding="utf-8").splitlines():
            sha, name = line.split("  ", 1)
            require(digest(root/name) == sha, name)
    folder = root/R77/"m04"/"record"
    manifest = json.loads((folder/"manifest.json").read_bytes())
    # Только годовые файлы, не обход всей описи с префиксами
    names = [f"{i}_year_{m}.json.gz" for i in range(3) for m in MODELS]
    for name in names+["risk.json", "totals.json"]:
        require(digest(folder/name) == manifest[name], "опись журнала "+name)
    return folder


def endpoint(doc, row, dates):
    name, i = row["model"], row["regime"]
    initial = doc["initial"]
    require((initial["date"], initial["nav_micro"], initial["model"]) ==
            ("2019-12-31", START, name), "начало пути")
    obs = doc["observations"]
    n = len(obs)
    require(0 < n <= len(dates) and [o["date"] for o in obs] == dates[:n], "календарь")
    last = obs[-1]
    advance = last["record"]["payload"]["advance"]
    account = advance["account"]
    exits = len(advance["unfilled_exits"])
    require((account["date"], account["model"], account["nav_micro"]) ==
            (last["date"], name, int(row["last_nav_micro"])), "оценка на границе")
    require((int(row["sessions"]), row["last_verified"], int(row["unfilled_exits"])) ==
            (n, last["date"], exits), "таблица путей")
    flow = advance["continuation"]["status"]
    require(("end" in doc) != ("local" in doc), "противоречивая граница")
    terminal = None
    if "end" in doc:
        end = doc["end"]
        require((end["stage"], end["model"], end["regime"], end["completed"]) ==
                ("year", name, i, len(dates)), "метка завершения")
        require(n == len(dates) and end["account"] == account and flow == "OK"
                and row["status"] == "COMPLETE" and exits == 0, "неполный год")
        terminal = account["nav_micro"]
        require(type(terminal) is int and terminal >= 0 and str(terminal) == row["terminal_micro"],
                "конечная оценка")
    else:
        local = doc["local"]
        require(flow == "STOP" and exits > 0 and local["status"] == "UNKNOWN" and
                row["status"] == local["reason"] == "REQUIRED_EXIT", "основание остановки")
        require(local["completed"] == n and local["last_verified"] == last["date"]
                and local["terminal_micro"] is None and not row["terminal_micro"],
                "остановка не дает конечной стоимости")
    return dict(model=name, regime=i, weight=row["weight"], sessions=n, last_verified=last["date"],
                status=row["status"], continuation=flow, blocked_exits=exits,
                annual_status="UNKNOWN" if terminal is None else "COMPLETE",
                terminal_micro=terminal)


def observations(root):
    folder = inventory(root)
    dates = [r["date"] for r in read_csv(root/R77.parent/"r71/layout/sessions.csv")]
    require(len(dates) == 252 and sorted(set(dates)) == dates and dates[-1] == "2020-12-30", "даты")
    rows = [r for r in read_csv(folder.parent/"paths.csv") if r["stage"] == "year"]
    by_key = {(r["regime"], r["model"]): r for r in rows}
    keys = [(str(i), m) for i in range(3) for m in MODELS]
    require(len(rows) == 9 and set(by_key) == set(keys), "файлы годовых итогов")
    exits = Counter((r["regime"], r["model"], r["date"])
                    for r in read_csv(folder.parent/"exits.csv"))
    values = {m: [] for m in MODELS}
    paths = []
    for i, m in keys:
        row = by_key[i, m]
        require(row["weight"] == mass(COUNTS[int(i)]), "вес режима")
        file = folder/f"{i}_year_{m}.json.gz"
        doc = json.loads(gzip.decompress(file.read_bytes()))
        path = endpoint(doc, row, dates)
        require(exits.pop((i, m, path["last_verified"]), 0) == path["blocked_exits"], "число отказов")
        paths.append(path)
        values[m].append(path["terminal_micro"])
    require(not exits, "лишняя запись остановки")
    totals = json.loads((folder/"totals.json").read_bytes())
    require(totals["terminal_micro"] == values, "итоги и журналы расходятся")
    require(all(row[:2] == [None, None] for row in values.values()) and values["M"][2] is None
            and values["B"][2] > values["H"][2] > START, "иная картина наблюдений")
    usage = sum(v["reserved"] for v in totals["usage"].values())
    return paths, values, usage, json.loads((folder/"risk.json").read_bytes())


def weak_orders():
    """Порядки в убывающем направлении, связи означают равенство, сумм здесь нет"""
    unique = set()
    for x, y, z in permutations(MODELS):
        for split1, split2 in product([True, False], repeat=2):
            groups = [[x]]
            for split, name in [(split1, y), (split2, z)]:
                if split:
                    groups.append([])
                groups[-1].append(name)
            unique.add(">".join("=".join(sorted(g)) for g in groups))
    return sorted(unique)


def relation(order, key):
    """+1 для отставания первой политики, −1 для ее преимущества"""
    groups = order.split(">")
    pos = {k: i for i, g in enumerate(groups) for k in g.split("=")}
    a, b = key.split("-")
    return (pos[a] > pos[b]) - (pos[a] < pos[b])


def majority(lags, wins):
    # Строгое большинство всей исходной массы, без перераспределения ничьих
    if not all(max(u, v) >= 5 for u, v in zip(lags, wins)):
        return "NO_STRICT_MAJORITY_IN_SOME_PAIR"
    for order in permutations(MODELS):
        label = ">".join(order)
        if all((relation(label, k) == 1) == (u >= 5) for k, u in zip(PAIRS, lags)):
            return label
    return "B>H>M>B" if wins[2] >= 5 else "H>B>M>H"


def joint_orders(values) -> tuple[dict, list, list]:
    all_orders = weak_orders()
    allowed = []
    for i in range(3):
        subset = []
        for order in all_orders:
            for pair in PAIRS:
                a, b = [values[m][i] for m in pair.split("-")]
                if a is not None and b is not None and relation(order, pair) != (a < b)-(a > b):
                    break
            else:
                subset.append(order)
        allowed.append(subset)
    rows, support, strict, outcomes = [], Counter(), Counter(), set()
    signs = {o: tuple(relation(o, k) for k in PAIRS) for o in all_orders}
    for triple in product(*allowed):
        columns = list(zip(*(signs[o] for o in triple)))
        lags = tuple(sum(n for n, s in zip(COUNTS, col) if s == 1) for col in columns)
        wins = tuple(sum(n for n, s in zip(COUNTS, col) if s == -1) for col in columns)
        support[lags] += 1
        no_ties = all("=" not in o for o in triple)
        if no_ties:
            strict[lags] += 1
        decision = majority(lags, wins)
        outcomes.add(decision)
        row: dict = dict(zip(("order_0", "order_1", "order_2"), triple))
        for pair, lost, won in zip(PAIRS, lags, wins):
            row[f"lag_{pair}"] = mass(lost)
            row[f"win_{pair}"] = mass(won)
            row[f"tie_{pair}"] = mass(9-lost-won)
        row["strict_mass_majority"] = decision
        rows.append(row)
    projected = [sorted(set(col)) for col in zip(*support)]
    corners = set(product(*[(col[0], col[-1]) for col in projected]))
    cartesian = set(product(*projected))
    # Для трех строгих отставаний x, y, z имеем y+z−1 <= x <= y+z
    basic = {(x, y, z) for x, y, z in cartesian if y+z-9 <= x <= y+z}
    require(set(support) <= basic, "нарушена транзитивность")

    def labels(points):
        return [list(map(mass, point)) for point in sorted(points)]

    summary = dict(order_direction="descending_capital", pair_sequence=PAIRS,
                   allowed_orders=allowed, weak_profiles=len(rows), strict_profiles=sum(strict.values()),
                   marginal_support={p: list(map(mass, col)) for p, col in zip(PAIRS, projected)},
                   independent_triples=len(cartesian), joint_triples=len(support),
                   strict_joint_triples=len(strict), possible_corners=labels(corners & set(support)),
                   excluded_corners=labels(corners - set(support)), majority_relations=sorted(outcomes),
                   elementary_consistent=len(basic),
                   elementary_but_unreachable=labels(basic-set(support)))
    triples = [dict(zip(PAIRS, map(mass, p)), weak_profiles=support[p], strict_profiles=strict[p])
               for p in sorted(support)]
    return summary, rows, triples


def interval(lo, hi):
    return dict(lower=lo if lo is not None else "-Infinity",
                upper=hi if hi is not None else "+Infinity",
                minimum_attained=lo is not None, maximum_attained=hi is not None)


def book_risk(row):
    """Минимум капитала ограничен сверху самым низким из полных исходов"""
    known = [(n, v) for n, v in zip(COUNTS, row) if v is not None]
    missing = 9-sum(n for n, _ in known)
    require(missing > 0, "применимо к неполным книгам М04")
    cap = min((v for _, v in known), default=None)
    bounds = interval(START-cap if cap is not None else None, START)
    probabilities = {}
    for threshold in (0, 10000, 25000):
        hits = sum(n for n, v in known if START-v > threshold*USD)
        probabilities[str(threshold)] = [mass(hits), mass(hits+missing)]
    verdict = "FAIL" if Q(probabilities["25000"][0]) > Q(1, 20) else "UNKNOWN"
    return dict(completed_mass=mass(9-missing), missing_mass=mass(missing),
                p_loss_above_usd=probabilities, min_capital_micro=interval(0, cap),
                var95_micro=bounds, es95_micro=bounds, verdict=verdict, point_micro=None,
                expected_log_bp=None)


def pair_risk(key, values, support):
    x, y = key.split("-")
    both = [(n, a, b) for n, a, b in zip(COUNTS, values[x], values[y])
            if a is not None and b is not None]
    known = sum(n for n, _, _ in both)
    x_cap = min(v for v in values[x] if v is not None)
    y_cap = min((v for v in values[y] if v is not None), default=None)
    delta = interval(-x_cap, y_cap)
    # Отдельная мера парной потери Y-X, не разность двух максимумов
    lower = max((b if b is not None else 0)-a
                for a, b in zip(values[x], values[y]) if a is not None)
    lag = [support[0], support[-1]]
    reverse = sum(n for n, a, b in both if b < a)
    return dict(completed_mass=mass(known), missing_mass=mass(9-known), p_x_lower=lag,
                p_y_lower=[mass(reverse), mass(9-known+reverse)],
                difference_var95_micro=delta, difference_es95_micro=delta,
                paired_loss_var95_micro=interval(lower, None),
                paired_loss_es95_micro=interval(lower, None), expected_log_diff_bp=None,
                point_difference_micro=None, annual_status="UNKNOWN")


def reconcile(books, pairs, hq):
    require(hq["status"] == "OK", "статус описи риска")
    for model, result in books.items():
        ref = hq["books"][model]
        require(result["missing_mass"] == ref["missing_mass"] and
                result["p_loss_above_usd"]["10000"] == ref["p10"] and
                result["p_loss_above_usd"]["25000"] == ref["p25"] and
                ref["verdict"] == result["verdict"] and ref["var95_micro"] is None
                and ref["es95_micro"] is None and ref["expected_log_bp"] is None,
                "расхождение с риском "+model)
    for key, result in pairs.items():
        ref = hq["pairs"][key]
        require(result["p_x_lower"] == ref["p_x_lower"] and
                result["missing_mass"] == ref["missing_mass"] and
                all(ref[k] is None for k in ("paired_var_micro", "var_diff_micro", "expected_log_diff_bp")),
                "расхождение с парой "+key)


def comparison(values) -> dict:
    b, h = values["B"][2], values["H"][2]
    with localcontext(Context(prec=90, rounding=ROUND_HALF_EVEN)):
        log_bp = (Decimal(b)/Decimal(h)).ln()*10_000
        return dict(regime=2, mass=mass(COUNTS[2]), B_micro=b, H_micro=h, diff_micro=b-h,
                    diff_bp_of_start=str(Q((b-h)*10_000, START)),
                    log_diff_bp=format(log_bp, ".6f"),
                    observed_part_of_mean_log_bp=format(log_bp*COUNTS[2]/9, ".6f"),
                    observed_part_of_mean_diff_micro=str(Q((b-h)*COUNTS[2], 9)))


def analyze(root) -> tuple[dict, list, list, list]:
    paths, values, usage, reference = observations(root)
    joint, orders, triples = joint_orders(values)
    books = {m: book_risk(row) for m, row in values.items()}
    pairs = {k: pair_risk(k, values, joint["marginal_support"][k]) for k in PAIRS}
    reconcile(books, pairs, reference)
    direct = comparison(values)
    done = sum(row["annual_status"] == "COMPLETE" for row in paths)
    summary = dict(source_commit=BASE, input_manifest_sha256=INVENTORY,
                   scope="US_2020_M04_JOINT_01", evidence="DEVELOPMENT_CONDITIONAL",
                   first="2019-12-31", last="2020-12-30", start_micro=START,
                   units=dict(micro_per_USD=USD, probability="exact_fraction",
                              log_diff_bp="10000 ln(B/H)", loss_micro="start_micro - terminal_micro"),
                   weights=list(map(mass, COUNTS)), paths=len(paths), complete=done,
                   stopped=len(paths)-done, blocked_sales=sum(p["blocked_exits"] for p in paths),
                   attempt="CLOSED", commands_in_source=usage, new_commands=0, new_runs=0,
                   continuation_on_block="STOP", annual_risk_status="UNKNOWN",
                   risk_json_check="MATCH", observed_B_H=direct, books=books, pairs=pairs,
                   joint=joint,
                   invalid_as_annual_estimate=dict(scope="ERROR_DEMONSTRATION_ONLY",
                        conditioning="B and H complete", p_B_lower="0", p_H_lower="1",
                        log_diff_bp=direct["log_diff_bp"], B_var95_es95_micro=START-direct["B_micro"],
                        H_var95_es95_micro=START-direct["H_micro"],
                        difference_var95_es95_micro=-direct["diff_micro"]))
    return summary, paths, orders, triples


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(root, dest):
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise FileExistsError("нужен пустой или новый каталог")
    sys.path.insert(0, str(HERE))
    from report import figure, section

    summary, paths, orders, triples = analyze(root)
    body = section(summary, orders)
    svg = figure(summary, triples)
    dest.mkdir(parents=True, exist_ok=True)
    table(dest/"coverage.csv", paths)
    table(dest/"order_profiles.csv", orders)
    table(dest/"joint_probabilities.csv", triples)
    text = json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    for name, value in [("summary.json", text), ("section.md", body), ("figure.svg", svg)]:
        (dest/name).write_text(value.rstrip()+"\n", encoding="utf-8", newline="\n")
    lines = [f"{digest(p)}  {p.name}\n" for p in sorted(dest.iterdir())]
    (dest/"sha256.txt").write_text("".join(lines), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
