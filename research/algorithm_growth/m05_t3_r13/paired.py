"""Парный VaR99 по сохраненным сводкам T2. Точные дроби, общий закон и ошибка."""

import csv
import gzip
import io
import json
from dataclasses import dataclass
from fractions import Fraction as Q
from hashlib import sha256
from itertools import combinations, groupby
from pathlib import Path


CAP = Path("research/algorithm_growth/annual_joint_caps")
REC = Path("research/algorithm_growth/m05_t2_r12/evidence")
HQ = Path("research/hq_reviews/r13")
DATES = dict(zip("ABC", ("2017-03-31", "2018-04-30", "2020-12-31")))
METHODS = ("kelly", "markowitz")
CONFIDENCE = Q(99, 100)
ERROR = Q(1, 100)
D = Q("2303.957476")
WEIGHTS = (Q(1, 9), Q(4, 9), Q(4, 9))
REGIME_FAMILIES = {"series": ["pair_12", "pair_34"], "separated": ["pair_13", "pair_24"]}

CONTROL_SHA = {
    "observed_9.json": "6f7052d0153b1a54d86cd1fbb62e7537bcb959f3a3fb77a30b81a86500eb2fed",
    "observed_85.json": "54af9d25498cbabb44a747e6e264322e733129b9bb45dcb27518e144d6ea42f0",
    "paired_review.txt": "260d786fb9576d9a5de05907406c34e43f7504bae172d8f4dcc4038a0bd29f79",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pinned(path, digest):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == digest, f"Неверный SHA-256 {path}")
    return raw


def unique_csv(raw):
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
    by_key = {row["key"]: row for row in rows}
    require(len(rows) == len(by_key) == 90, "Ожидаются 90 разных полных ключей")
    return by_key


@dataclass(frozen=True)
class Atom:
    key: str
    digest: str
    constant: Q
    slope: Q
    rights: Q
    base_mass: Q
    mass_slope: Q

    def loss(self, error, amount=0):
        return self.constant + self.slope * error + amount

    def mass(self, q):
        return self.base_mass + self.mass_slope * q


@dataclass(frozen=True)
class Span:
    lower: Q
    upper: Q
    left_closed: bool
    right_closed: bool

    def interior(self):
        return (self.lower + self.upper) / 2

    def has(self, q):
        return (self.lower < q or (self.left_closed and self.lower == q)) and (
            q < self.upper or (self.right_closed and q == self.upper)
        )

    def exported(self):
        left = "[" if self.left_closed else "("
        right = "]" if self.right_closed else ")"
        return {
            "q_lower": str(self.lower),
            "q_upper": str(self.upper),
            "q_lower_closed": self.left_closed,
            "q_upper_closed": self.right_closed,
            "q_interval": f"{left}{self.lower},{self.upper}{right}",
        }


def read_support(base, sol, u4):
    protocol = pinned(base / CAP / "protocol.json",
                      "1832e3164d758b5af9d9dd8ea4a8c9a3c1a86548cab8a87e12e4ace6588f36a7")
    transfer = pinned(base / CAP / "transfer/protocol.json",
                      "c1afffac6a4e55dc678c9f310c27f4cd2c50861c283b005ec6a5321cf17a6337")
    plan = json.loads(protocol)
    require(plan["families"] == REGIME_FAMILIES and plan["regimes"] == [0, 1, 2]
            and Q(plan["profiles"]["conservative"]["confidence"]) == CONFIDENCE
            and plan["initial_usd"] == 100000 and plan["origin"] == DATES["C"], "Протокол VaR99")
    ab = pinned(base / CAP / "transfer/paths.json.gz",
                "a0d5a7377d1cf136aa4a31bff7735b3a4487e475b0c1e0443c99a32ff8fe8e73")
    c = pinned(base / CAP / "paths.json.gz",
               "392b61a7a54295722c022f91d16b745cd0f17deed7b2124869f664b0bd2ffccb")
    archive = json.loads(gzip.decompress(ab))
    archive[plan["origin"]] = json.loads(gzip.decompress(c))
    require(set(archive) == set(DATES.values()), "Календари")
    official = unique_csv(pinned(sol / REC / "t2_status.csv",
                                 "d72eb78b9d54d020ef417bad8a7db5bfab313870300dc56dca29149fff3c5b36"))
    review = json.loads(pinned(sol / REC / "independent-review.json",
                               "1b048b71c63bbe04c265cfdc7896d29d468efa1d79c59c781cacd2d5f17421a7"))["books"]
    prior = unique_csv(pinned(u4 / "M05_U2/classification.csv",
                              "85a73751e13347c02203293de428fb5f9c613c9e567ae02689f92756a4e52599"))
    require(official.keys() == review.keys() == prior.keys(), "Состав 90 ключей")
    books, aliases, t1 = {}, {}, {}
    for calendar, origin in DATES.items():
        digest = sha256(protocol if calendar == "C" else
                        b"\0".join((protocol, transfer, origin.encode()))).hexdigest()
        require(len(archive[origin]) == 3, f"Три режима {origin}")
        for mode, source in enumerate(archive[origin]):
            weight = WEIGHTS[mode]
            require(source["mode"] == mode and source["protocol_sha256"] == digest
                    and Q(source["market"]["weight"]) == weight, f"Режим {origin}/{mode}")
            for method in METHODS:
                paths = source["results"][f"conservative/{method}/20"]
                require(paths.keys() == plan["access"].keys(), f"Маски {origin}/{mode}/{method}")
                for mask, item in paths.items():
                    key = f"{origin}/{mode}/{method}/{mask}"
                    row, receipt, old = official[key], review[key], prior[key]
                    trace = item["trace_sha256"]
                    require(trace == row["trace_sha256"] == row["trace_seen_sha256"]
                            == receipt["trace_sha256"] == old["trace_sha256"]
                            and Q(row["regime_weight"]) == weight and row["status"] == "PASS", key)
                    nav, equity = Q(item["nav_usd"]), Q(item["retained_equity_usd"])
                    rights = Q(receipt["rights_accrued_usd"]) - Q(receipt["rights_paid_usd"])
                    require(nav == Q(row["nav_usd"]) == Q(old["nav"])
                            and equity == Q(row["equity_usd"]) == Q(old["E"])
                            and rights == Q(row["R_usd"]) == Q(receipt["dividend_receivables_usd"])
                            and rights >= 0, f"Деньги {key}")
                    a, b = 100000 - nav + equity / 5, 4 * equity / 5
                    require(aliases.setdefault(trace, (method, a, b, rights)) == (method, a, b, rights),
                            f"Противоречащие привязки {trace}")
                    require(a + ERROR * b + rights == Q(row["loss_after_writeoff_usd"]),
                            f"Формула потери {key}")
                    if row["batch"] == "T1":
                        require(rights == 0, f"Остаток T1 {key}")
                        t1[trace] = rights
                    base_mass, mass_slope = (weight, -weight) if mask == "base" else (Q(0), weight / 2)
                    books[calendar, method, mode, mask] = Atom(key, trace, a, b, rights, base_mass, mass_slope)
    require(len(books) == 90 and len(aliases) == 85 and len(t1) == 3, "Привязки T2 и T1")
    return books, {h: item[-1] for h, item in aliases.items()}, t1


def order(atoms, amounts, error):
    return sorted(atoms, key=lambda a: (a.loss(error, amounts.get(a.digest, 0)), a.key))


def active(ordered, q):
    mass = Q(0)
    for atom in ordered:
        mass += atom.mass(q)
        if mass >= CONFIDENCE:
            return atom
    raise ValueError("Неполная масса распределения")


def q_knots(orders):
    # Квантиль меняет индекс, когда CDF какого-либо префикса достигает 99%
    knots = {Q(0), Q(1)}
    for ordered in orders:
        a = b = Q(0)
        for atom in ordered:
            a += atom.base_mass
            b += atom.mass_slope
            if b and 0 < (q := (CONFIDENCE - a) / b) < 1:
                knots.add(q)
        require(a == 1 and b == 0, "Неполная масса закона")
    return sorted(knots)


def partition(knots):
    for i, point in enumerate(knots):
        if i:
            yield Span(knots[i - 1], point, False, False)
        yield Span(point, point, True, True)


def merge(parts, key):
    for _, batch in groupby(parts, key=lambda p: key(p[1])):
        first, *rest = batch
        start, item = first
        end = rest[-1][0] if rest else start
        yield Span(start.lower, end.upper, start.left_closed, end.right_closed), item


def rank_certificate(atoms):
    """Границы разностей на общем интервале ошибки и по хешам списаний."""
    gaps, tied = [], 0
    for x, y in combinations(atoms, 2):
        center = x.constant - y.constant
        half_width = ERROR * abs(x.slope - y.slope)
        down, up = (0, 0) if x.digest == y.digest else (y.rights, x.rights)
        low, high = center - half_width - down, center + half_width + up
        if low > 0 or high < 0:
            gaps.append(min(abs(low), abs(high)))
        elif low == high == 0:
            tied += 1
        else:
            raise ValueError(f"Возможна смена порядка при частичном списании {x.key}, {y.key}")
    return gaps, tied


def witness(calendar, family, q, error, k, m, rk, rm):
    vk, vm = k.loss(error, rk), m.loss(error, rm)
    return {
        "calendar": calendar, "origin": DATES[calendar], "family": family,
        "q": str(q), "error": str(error), "kelly_key": k.key, "markowitz_key": m.key,
        "kelly_writeoff": str(rk), "markowitz_writeoff": str(rm),
        "kelly_var": str(vk), "markowitz_var": str(vm), "difference": str(vk - vm),
    }


def band(calendar, family, q, k, m, low, high):
    # После сертификата порядка квантили аффинны по общей ошибке и списанию
    return {
        "minimum": min((witness(calendar, family, q, e, k, m, *low) for e in (-ERROR, ERROR)), key=difference),
        "maximum": max((witness(calendar, family, q, e, k, m, *high) for e in (-ERROR, ERROR)), key=difference),
    }


def difference(point):
    return Q(point["difference"])


def actual_group(calendar, family, policies):
    baseline = tuple(order(atoms, {}, Q(0)) for atoms in policies)
    intervals = [(span, tuple(active(ordered, span.interior()) for ordered in baseline))
                 for span in partition(q_knots(baseline))]
    result = []
    for span, _ in merge(intervals, key=lambda pair: tuple((a.constant, a.slope, a.rights) for a in pair)):
        q = next((point for point in (Q(1, 10), Q(1, 2)) if span.has(point)), span.interior())
        k, m = (active(ordered, q) for ordered in baseline)
        result.append({
            "calendar": calendar, "origin": DATES[calendar], "family": family, **span.exported(),
            "kelly_R": str(k.rights), "markowitz_R": str(m.rights),
            "kelly_digest": k.digest, "markowitz_digest": m.digest,
            "zero": band(calendar, family, q, k, m, (0, 0), (0, 0)),
            "full": band(calendar, family, q, k, m, (k.rights, m.rights), (k.rights, m.rights)),
            "partial": band(calendar, family, q, k, m, (0, m.rights), (k.rights, 0)),
            "partial_shift": [str(-m.rights), str(k.rights)],
        })
    return result


def error_knots(policies, amounts):
    knots = {-ERROR, ERROR}
    for atoms in policies:
        for x, y in combinations(atoms, 2):
            if x.slope != y.slope:
                root = (y.loss(0, amounts.get(y.digest, 0)) - x.loss(0, amounts.get(x.digest, 0))) / (x.slope - y.slope)
                if -ERROR < root < ERROR:
                    knots.add(root)
    return sorted(knots)


def conditional_group(calendar, family, policies, amounts):
    # Между пересечениями прямых порядок фиксирован. Внутренние точки
    # дают границы по q, а минимум при каждом q достигается в узле ошибки
    knots = error_knots(policies, amounts)
    endpoint_orders = [(e, [order(atoms, amounts, e) for atoms in policies]) for e in knots]
    all_orders = [ordered for _, pair in endpoint_orders for ordered in pair]
    for a, b in zip(knots, knots[1:]):
        all_orders.extend(order(atoms, amounts, (a + b) / 2) for atoms in policies)
    spans = list(partition(q_knots(all_orders)))

    def lowest(q):
        points = []
        for error, (k_order, m_order) in endpoint_orders:
            k, m = active(k_order, q), active(m_order, q)
            points.append(witness(calendar, family, q, error, k, m,
                                  amounts.get(k.digest, 0), amounts.get(m.digest, 0)))
        return min(points, key=difference)

    return [{**span.exported(), **lowest(span.interior())}
            for span, _ in merge([(s, lowest(s.interior())) for s in spans], difference)]


def conditional(governed, supplied, groups, t1):
    unknown_markowitz = {a.digest for _, atoms in groups.values() for a in atoms}
    amounts = {h: D for h in unknown_markowitz}
    amounts.update(t1)
    amounts.update(supplied)
    require(len(governed["clauses"]) == 10 and not governed["mixed"], "Область U4")
    conditions = []
    for clause in governed["clauses"]:
        slacks = {h: str(Q(threshold) - amounts[h]) for h, threshold in clause["limits"].items()}
        strict = any(Q(v) > 0 for v in slacks.values())
        require(strict, f"Нарушена строгая грань U4 {clause['limits']}")
        conditions.append({"limits": clause["limits"], "strict_slack": slacks, "passed": strict})
    relative = [p for (calendar, family), group in groups.items()
                for p in conditional_group(calendar, family, group, amounts)]
    minimum = min(relative, key=difference)
    require(difference(minimum) > 0, "Знак в условной области U4")
    omit = []
    for h in sorted(supplied):
        higher = {**amounts, h: D}
        possible = [p for (calendar, family), group in groups.items() if any(a.digest == h for a in group[1])
                    for p in conditional_group(calendar, family, group, higher)]
        worst = min(possible, key=difference)
        key = next(a.key for _, ms in groups.values() for a in ms if a.digest == h)
        require(difference(worst) <= 0, f"Не подтверждена необходимость {key}")
        omit.append({"digest": h, "key": key, "minimum": worst})
    return {
        "D": str(D),
        "observed": {h: str(r) for h, r in sorted(supplied.items())},
        "known_t1": {h: str(r) for h, r in sorted(t1.items())},
        "positive": sum(r > 0 for r in supplied.values()),
        "zero": sum(r == 0 for r in supplied.values()),
        "conditions": conditions,
        "minimum": minimum,
        "pieces": relative,
        "omit": omit,
    }


def compare_controls(hq, pieces, nine, solid, gap, ties):
    controls = {name: pinned(hq / HQ / name, digest) for name, digest in CONTROL_SHA.items()}
    for name, mapping in (("observed_9.json", nine["observed"]), ("observed_85.json", solid)):
        expected = json.loads(controls[name])["fixed"]
        require({h: Q(v) for h, v in expected.items()} == {h: Q(v) for h, v in mapping.items()},
                f"Подстановка штаба {name}")
    rows = []
    omissions = {}
    for line in controls["paired_review.txt"].decode().splitlines():
        row = line.split()
        if len(row) == 9 and row[0] in DATES and row[1] in REGIME_FAMILIES:
            rows.append((*row[:3], *map(Q, row[3:])))
        if line.startswith("pair orders strict / tied / minimum gap USD"):
            require((int(row[-3]), int(row[-2]), Q(row[-1])) == (len(gap), ties, min(gap)), "Порядок потерь")
        if line.startswith("conditional nine observed lowest USD"):
            low = nine["minimum"]
            require((Q(row[-4]), *row[-3:]) == (difference(low), low["calendar"], low["family"],
                                                low["q_interval"]), "Условный минимум штаба")
        if line.startswith("conditional omit "):
            omissions[row[2]] = Q(row[-1])
    recovered = [
        (p["calendar"], p["family"], p["q_interval"], difference(p["zero"]["minimum"]),
         difference(p["zero"]["maximum"]), difference(p["full"]["minimum"]),
         difference(p["full"]["maximum"]), Q(p["kelly_R"]), Q(p["markowitz_R"]))
        for p in pieces
    ]
    require(len(rows) == len(recovered) == 14 and rows == recovered, "Участки q штаба")
    labels = {origin: calendar for calendar, origin in DATES.items()}
    actual_omissions = {}
    for row in nine["omit"]:
        origin, mode, _, mask = row["key"].split("/")
        actual_omissions[f"{labels[origin]}/{mode}/{mask}"] = difference(row["minimum"])
    require(omissions == actual_omissions, "Контроль снятия каждого ограничения U4")
    return dict(CONTROL_SHA)


def compute(base: Path, hq: Path, sol: Path, u4: Path) -> dict:
    """Получить общий источник таблиц, текста и рисунка без торгового движка."""
    books, solid, t1 = read_support(base, sol, u4)
    keys = json.loads(pinned(u4 / "M05_U4/nine.json",
                             "6e26938b09ff16cb34c6fa7e7c4657840071b56521e9891ef55bc880132b5836"))["fixed"]
    region = json.loads(pinned(u4 / "M05_U4/result.json",
                               "8ab9a98a7a50f1c6d79d35e9cdebc71788ecbd4cf2916529f63a5fd22cb8d08b"))
    require(len(keys) == 9 and all(Q(x) == 0 for x in keys.values()) and not keys.keys() & t1.keys()
            and Q(region["D"]) == D and {h: Q(r) for h, r in region["fixed"].items()} == t1,
            "Исходная условная область U4")
    supplied = {h: solid[h] for h in keys}
    require(sorted(r for r in supplied.values() if r) == [Q("0.99"), Q("1.32")], "Девять остатков T2")

    groups, pieces, bands, gaps, ties = {}, [], [], [], 0
    for calendar in DATES:
        for family, masks in REGIME_FAMILIES.items():
            opts = tuple([books[calendar, method, i, mask] for i in range(3) for mask in ("base", *masks)]
                         for method in METHODS)
            groups[calendar, family] = opts
            for atoms in opts:
                strict, tied = rank_certificate(atoms)
                gaps.extend(strict)
                ties += tied
            block = actual_group(calendar, family, opts)
            pieces.extend(block)
            bands.append({
                "calendar": calendar, "origin": DATES[calendar], "family": family,
                "minimum": str(min(difference(p["full"]["minimum"]) for p in block)),
                "maximum": str(max(difference(p["full"]["maximum"]) for p in block)),
            })

    nine = conditional(region, supplied, groups, t1)
    checked = compare_controls(hq, pieces, nine, solid, gaps, ties)
    minimum = min((p["full"]["minimum"] for p in pieces), key=difference)
    maximum = max((p["full"]["maximum"] for p in pieces), key=difference)
    affected = [p for p in pieces if any(Q(v) for v in p["partial_shift"])]
    require(difference(minimum) > 0 and len(affected) == 1, "Полный знак и эффект списания")
    return {
        "price_error": {"mode": "shared", "lower": str(-ERROR), "upper": str(ERROR)},
        "confidence": str(CONFIDENCE),
        "full": {"minimum": minimum, "maximum": maximum, "groups": bands, "pieces": pieces},
        "partial": {
            "maximum_reduction": str(max(Q(p["markowitz_R"]) for p in pieces)),
            "maximum_increase": str(max(Q(p["kelly_R"]) for p in pieces)),
            "affected": affected,
            "pair_order": {"strict": len(gaps), "tied": ties, "minimum_gap": str(min(gaps))},
        },
        "nine": nine,
        "control_sha256": checked,
    }
