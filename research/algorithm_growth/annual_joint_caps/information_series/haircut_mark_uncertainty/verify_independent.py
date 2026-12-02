"""Reconstruct strict Kelly haircut crossings from the frozen nominal account reports."""

from collections import Counter
from fractions import Fraction as F
from functools import cache
from gzip import decompress
from hashlib import sha256
from itertools import combinations, pairwise
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
ANNUAL = HERE.parent.parent
CALENDARS = ("2017-03-31", "2018-04-30", "2020-12-31")
MASSES = (F(1, 9), F(4, 9), F(4, 9))
CAPS = (0, 20, 40, 60, 80)
EPS = tuple(F(x, 10000) for x in (1, 10, 50, 100))
LIMIT = F(1, 100)
MEMBERS = {"series": ("base", "pair_12", "pair_34"), "separated": ("base", "pair_13", "pair_24")}
SERIES5 = ("series", F(1, 20))
SERIES97 = ("series", F(97, 100))
SEPARATED = ("separated", F(1, 50))
KNOWN = {
    (*SERIES5, F(0), 60): F(1583177449, 8289430000),
    (*SERIES5, F(9, 200), 60): F(1583177449, 8289430000),
    (*SERIES97, F(9, 200), 60): F(6667405517, 28803660000),
    (*SEPARATED, F(0), 80): F(12789827091, 56775670000),
    (*SERIES5, F(1), 60): F(1583177449, 8289430000),
    (*SERIES97, F(1), 60): F(1583177449, 8289430000),
    (*SEPARATED, F(1), 80): F(3030577, 29381250),
}


def checked_file(path, digest):
    raw = path.read_bytes()
    assert sha256(raw).hexdigest() == digest, path
    return raw


def json_file(path):
    return json.loads(path.read_bytes())


def books():
    calibration = json_file(ANNUAL / "calibration.json")
    regimes = sorted(calibration["regimes"], key=lambda r: r["id"])
    assert [r["levels"][1] < r["levels"][0] for r in regimes] == [True, True, False]
    assert tuple(F(r["weight"]) for r in regimes) == MASSES
    calendars = json.loads(decompress((ANNUAL / "transfer/paths.json.gz").read_bytes()))
    calendars["2020-12-31"] = json.loads(decompress((ANNUAL / "paths.json.gz").read_bytes()))
    assert set(calendars) == set(CALENDARS)
    result = {}
    for date, data in calendars.items():
        modes = sorted(data, key=lambda x: x["mode"])
        assert [x["mode"] for x in modes] == [0, 1, 2]
        for cap in CAPS:
            path = f"conservative/kelly/{cap}"
            for group, members in MEMBERS.items():
                accounts = []
                for i, mode in enumerate(modes):
                    assert F(mode["market"]["weight"]) == MASSES[i]
                    outcomes = []
                    for leaf in members:
                        row = mode["results"][path][leaf]
                        nav, equity = F(row["nav_usd"]), F(row["retained_equity_usd"])
                        assert row["complete"] and row["marks"] == 253 and equity >= 0
                        assert 100000-nav == F(row["loss_usd"])
                        outcomes.append((nav - equity, equity))
                    accounts.append(tuple(outcomes))
                result[date, group, cap] = tuple(accounts)
    return result


@cache
def vertices(q, delta):
    # The moment fixes r2=(9q-r0-4r1)/4. Clip the remaining plane by eight half-spaces.
    halfspaces = ((-1, 0, 0), (1, 0, 1), (0, -1, 0), (0, 1, 1), (1, 4, 9*q),
                  (-1, -4, 4-9*q), (1, -1, delta), (-1, 1, delta))
    pts = set()
    for (a, b, c), (d, e, f) in combinations(halfspaces, 2):
        det = a*e-b*d
        if det:
            x, y = F(c*e-b*f, det), F(a*f-c*d, det)
            if all(A*x+B*y <= C for A, B, C in halfspaces):
                pts.add((x, y, (9*q-x-4*y)/4))
    assert pts and all(sum(p*r for p, r in zip(MASSES, rates)) == q for rates in pts)
    return pts


@cache
def upper(flags, q, delta):
    def probability(law):
        total = F(0)
        for mass, rate, (base, first, second) in zip(MASSES, law, flags):
            total += mass * ((1-rate)*base + rate*first/2 + rate*second/2)
        return total
    return max(map(probability, vertices(q, delta)))


def risks(accounts, conditions, cap, h):
    family, q, d = conditions
    result = {}
    for date in CALENDARS:
        modes = accounts[date, family, cap]
        flags = tuple(tuple(nonstock+(1-h)*stock < 90000 for nonstock, stock in group) for group in modes)
        result[date] = upper(flags, q, d)
    return result


def events(accounts, family, cap):
    events = {F(0), F(1)}
    for date in CALENDARS:
        for mode in accounts[date, family, cap]:
            for nonstock, equity in mode:
                if equity:
                    knot = 1 - (90000-nonstock)/equity
                    if 0 < knot < 1:
                        events.add(knot)
    return sorted(events)


def at_and_after(accounts, key, counter):
    family, q, delta, cap = key
    knots = events(accounts, family, cap)
    cut = None
    for a, b in pairwise(knots):
        ra, rb = (risks(accounts, key[:3], cap, k) for k in (a, b))
        mid = risks(accounts, key[:3], cap, (a+b)/2)
        assert all(ra[x] <= mid[x] == rb[x] for x in CALENDARS)
        counter["open_intervals"] += 1
        if max(ra.values()) <= LIMIT < max(mid.values()):
            assert cut is None
            cut = (a, b, ra, mid)
    assert cut is not None and cut[0] == KNOWN[key]
    return cut


def fdict(table):
    return {k: F(v) for k, v in table.items()}


def shifted_regions(accounts, key, band, cutoff, counter):
    cond, cap = key[:3], key[3]
    eps = F(band["epsilon"])
    all_end, some_end = F(band["all_price_pass_through_h"]), F(band["some_price_pass_through_h"])
    assert 0 < all_end < some_end < 1 and (1-all_end)*(1-eps) == 1-cutoff == (1-some_end)*(1+eps)
    rows = band["risk_region_checks"]
    mid = F(rows["between_edges_midpoint"]["actual_h"])
    above = F(rows["above_second_edge"]["actual_h"])
    assert all_end < mid < some_end < above <= 1
    for actual, name in ((all_end, "at_first_edge_adverse"), (mid, "between_edges_midpoint"),
                         (some_end, "at_second_edge_favorable"), (above, "above_second_edge")):
        row = rows[name]
        for sign, label in ((-1, "favorable"), (1, "adverse")):
            effective = 1 - (1-actual)*(1-sign*eps)
            r = risks(accounts, cond, cap, effective)
            assert (max(r.values()) <= LIMIT) == (effective <= cutoff)
            if label in name:
                assert r == fdict(row["risk_by_calendar"])
            elif label+"_h_eff" in row:
                assert F(row[label+"_h_eff"]) == effective and fdict(row[label+"_risk_by_calendar"]) == r
            counter["shifted_extreme_calendar_risks"] += len(r)
    # Strictly above the favorable upper edge and strictly below the adverse lower edge
    # are certified for the whole interval by monotonicity of each stock component.
    assert 0 < 1-eps and 0 < 1+eps
    counter["uncertainty_bands"] += 1


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    raw = (HERE / "result.json").read_bytes()
    doc = json.loads(raw)
    proto = json.loads(checked_file(HERE/"protocol.json", doc["protocol_sha256"]))
    checked_file(HERE/"run.py", doc["run_source_sha256"])
    for filename, digest in proto["source_hashes_relative_to_annual_joint_caps"].items():
        checked_file(ANNUAL/filename, digest)
    for name in ("continuous_haircut", "terminal_mark_accuracy"):
        source = json_file(HERE.parent/name/"protocol.json")
        for filename, digest in source["sha256_relative_to_annual_joint_caps"].items():
            checked_file(ANNUAL/filename, digest)
    accuracy = json_file(HERE.parent/"terminal_mark_accuracy"/"result.json")
    earlier = json_file(HERE.parent/"continuous_haircut"/"result.json")
    scenarios = {(row["family"], F(row["q"]), F(row["delta"]), F(row["epsilon"]), row["scenario"]): row
                 for row in accuracy["scenarios"] if row["method"] == "kelly" and F(row["haircut"]) == F(1, 5)}
    source = books()
    counter = Counter()
    cuts = {key: at_and_after(source, key, counter) for key in KNOWN}
    for key in KNOWN:
        if key[2] == 1:
            assert len({tuple(law) for law in vertices(key[1], key[2]) if law[0] != law[1]}) > 0
            comparison, = (r for r in earlier["comparisons"] if r["method"] == "kelly"
                           and (r["family"], F(r["q"]), F(r["delta"])) == key[:3])
            assert any(F(row["through"]) == cuts[key][0] and key[3] in row["admission"]["passing_caps_pct"]
                       for row in comparison["phases"])
            assert key[3] not in comparison["phases"][-1]["admission"]["passing_caps_pct"]
    historical = {(x["family"], F(x["q"]), F(x["delta"])): x["phases"] for x in earlier["comparisons"]
                  if x["method"] == "kelly"}
    seen = set()
    for row in doc["controls"]:
        c = row["control"]
        key = (c["family"], F(c["q"]), F(c["delta"]), int(c["cap_pct"]))
        assert c["method"] == "kelly" and key in KNOWN and key not in seen
        seen.add(key)
        star, nxt, on, past = cuts[key]
        bc = row["boundary_checks"]
        assert F(row["h_star"]) == F(bc["h_star"]) == star
        assert F(bc["next_book_event"]) == nxt and star < F(bc["post_boundary_probe_h"]) < nxt
        assert fdict(bc["risk_at_h_star_by_calendar"]) == on
        assert fdict(bc["risk_immediately_after_by_calendar"]) == past
        assert {F(x["epsilon"]) for x in row["price_error_bands"]} == set(EPS)
        for band in row["price_error_bands"]:
            shifted_regions(source, key, band, star, counter)
        signs = {"baseline": 0, "favorable_higher_terminal_mark": -1, "adverse_lower_terminal_mark": 1}
        for probe in row["risks_at_haircut_20_percent"]:
            eps, direction = F(probe["epsilon"]), probe["direction"]
            h = 1-(1-F(1, 5))*(1-signs[direction]*eps)
            assert F(probe["effective_haircut"]) == h
            indexed = {(date, cap): risk for cap in CAPS for date, risk in risks(source, key[:3], cap, h).items()}
            maxima = {str(cap): max(indexed[day, cap] for day in CALENDARS) for cap in CAPS}
            assert fdict(probe["worst_upper_risk_by_cap"]) == maxima
            passing = [cap for cap in CAPS if maxima[str(cap)] <= LIMIT]
            assert probe["passing_caps_pct"] == passing and probe["selected_pct"] == max(passing)
            earlier_row = scenarios.get((*key[:3], eps, direction))
            published = {(r["origin"], int(r["cap_pct"])): F(r["risk"]) for r in probe["calendar_cap_upper_risk"]}
            assert published == indexed
            counter["published_endpoint_calendar_risks"] += len(published)
            if h <= F(1, 5) and key[:3] in historical:
                # Phases partition the range by inclusive right endpoints.
                matched = next(x for x in historical[key[:3]] if h <= F(x["through"]))
                assert passing == matched["admission"]["passing_caps_pct"]
                assert max(passing) == matched["admission"]["selected_pct"]
                counter["historical_continuous_admissions"] += 1
            if earlier_row:
                saved = {(r["origin"], int(r["cap_pct"])): F(r["risk"]) for r in earlier_row["calendar_cap_upper_risk"]}
                assert saved == indexed
                counter["terminal_accuracy_calendar_risk_comparisons"] += len(indexed)
    assert seen == set(KNOWN)
    assert counter["terminal_accuracy_calendar_risk_comparisons"] == 540
    assert counter["published_endpoint_calendar_risks"] == 945
    assert counter["historical_continuous_admissions"] == 30
    print("result_sha256", sha256(raw).hexdigest())
    print("reference_controls_rebuilt", len(cuts), "published_controls", len(seen), "calendar_count", len(CALENDARS))
    for k in sorted(counter):
        print(k, counter[k])
    print("full_path_delta_1", "series_q05_and_q97_cap60", KNOWN[*SERIES5, F(1), 60],
          "separated_q02_cap80", KNOWN[*SEPARATED, F(1), 80])
    print("h20_epsilon100bp_effective_favorable_adverse", F(24, 125), F(26, 125))


if __name__ == "__main__":
    main()
