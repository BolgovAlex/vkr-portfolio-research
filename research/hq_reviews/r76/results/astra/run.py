"""R76 Astra. Воспроизведение на вымышленных конечных стоимостях"""

from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as Q
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import KEYS, process
from sensitivity import distances, geometry

MANIFEST = "2378fa3833cae870e880859bec3e622d2d8a2fc4a75f3342611454cb3739be8d"
BASE_SHA = "ceceda5ab2e20e6132dc6ae6d36cf548f5961aba"
USD = 1_000_000


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reference(root):
    inventory = HERE/"inputs.sha256"
    if digest(inventory) != MANIFEST:
        raise ValueError("изменена опись входов")
    for line in inventory.read_text(encoding="utf-8").splitlines():
        sha, name = line.split("  ", 1)
        if digest(root/name) != sha:
            raise ValueError(f"изменен вход {name}")
    path = root/"research/hq_reviews/r75/results/astra/adapter.py"
    spec = importlib.util.spec_from_file_location("astra_r75_reference", path)
    if not spec or not spec.loader:
        raise ImportError(path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.process


def request(b, h, m) -> dict:
    return dict(op="log_attribution", terminal_micro=dict(B=list(b), H=list(h), M=list(m)))


def examples():
    # Только три заданных конца года, без каких-либо промежуточных состояний
    k = 100_000*USD
    flat = [k]*3

    def money(*dollars):
        return [v*USD for v in dollars]

    return {
        "chapter": request(money(200000, 100000, 100000), money(128000, 125000, 64000),
                           money(390625, 64000, 100000)),
        "tie": request([k*625//256, k*4//5, k], flat, flat),
        "strict": request([k*5//4]*3, flat, [k*4//5]*3),
        "endpoint": request([k*5//4, k*5//4, k], flat, [k*4//5]*3),
        "two_donors": request([k*125//64, k*25//16, k*4//5], [k*5//4]*3, flat),
        "rounding": request([k+1, k, k], [k, k-1, k], [k, k+1, k]),
        "ordinary": request(money(92000, 118000, 85000), money(89000, 111000, 99000), flat),
        "zero": request([0, k, k], [k*4//5]*3, flat),
        "missing": request([None, k, k], [k*4//5]*3, [None, None, k]),
        "no_observations": request([None]*3, [None]*3, [None]*3),
    }


def compare(accounts, response, previous):
    legacy = previous(dict(op="annual_risk", valid_common=True, terminal_micro=accounts))
    if response["status"] != "OK" or legacy["status"] != "OK":
        raise AssertionError((response, legacy))
    checks = {}
    for key in KEYS:
        pair = response["pairs"][key]
        ref = legacy["pairs"][key]
        first, second = [legacy["books"][m]["expected_gain_micro"] for m in key.split("-")]
        cash = None if first is None or second is None else str(Q(first)-Q(second))
        expected = [ref["missing_mass"], ref["expected_log_diff_bp"], cash]
        current = [pair["missing_mass"], pair["expected_log_diff_bp"], pair["expected_diff_micro"]]
        if current != expected:
            raise AssertionError((key, accounts, current, expected))
        checks[key] = dict(match=True, log_defined=expected[1] is not None, cash_defined=cash is not None)
    return checks


def telescope(accounts, response):
    result = []
    for i, (b, h, m) in enumerate(zip(*(accounts[key] for key in "BHM"))):
        item: dict = dict(regime=i, usd_identity=None, ratios=None, log_identity=None)
        if None not in (b, h, m):
            diff = {k: response["pairs"][k]["diff_micro"][i] for k in KEYS}
            if diff["B-M"] != diff["B-H"] + diff["H-M"] or diff["B-M"] != b-m:
                raise AssertionError(diff)
            item.update(usd_identity=True)
            if min(b, h, m) > 0:
                ratios = {"B-M": Q(b, m), "B-H": Q(b, h), "H-M": Q(h, m)}
                if ratios["B-M"] != ratios["B-H"]*ratios["H-M"]:
                    raise AssertionError(ratios)
                item.update(log_identity=True, ratios={k: str(v) for k, v in ratios.items()})
        result.append(item)
    return result


def rejected():
    tests = {
        "absent": {"op": "log_attribution"},
        "boolean": request([True, 1, 1], [1]*3, [1]*3),
        "negative": request([1]*3, [1]*3, [1, -1, 1]),
        "bad_shape": request([1], [1]*3, [1]*3),
    }
    out = {}
    for case, req in tests.items():
        res = process(req)
        target = "UNKNOWN" if case == "absent" else "STOP"
        if res["status"] != target or not res["reason"] or "pairs" in res:
            raise AssertionError(res)
        out[case] = dict(request=req, response=res)
    return out


def evaluate(root) -> dict:
    previous = reference(root)
    cases, proofs, checks, radii = {}, {}, {}, {}
    for case, req in examples().items():
        accounts = req["terminal_micro"]
        res = process(req)
        checks[case] = compare(accounts, res, previous)
        proofs[case] = telescope(accounts, res)
        cases[case] = dict(request=req, response=res)
        radii[case] = distances(accounts)
    area = geometry(radii["chapter"])
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 80, ROUND_HALF_EVEN
        for key, roots in area["critical"].items():
            exact = [None if t is None else format(Decimal(Q(t).numerator)/Q(t).denominator, ".12f")
                     for t in roots]
            if cases["chapter"]["response"]["pairs"][key]["critical_mass"] != exact:
                raise AssertionError(key)
    counts = [v for case in checks.values() for v in case.values()]
    summary = dict(source_commit=BASE_SHA, input_manifest_sha256=MANIFEST, scope="SYNTHETIC_ONLY",
                   experiment="US_2020_M04_JOINT_01", admission="NOT_GRANTED", market_runs=0,
                   decision_calls=0, annual_market_result="UNKNOWN", invalid_input="STOP",
                   cases=len(cases), r75_comparisons=len(counts),
                   full_log_checks=sum(c["log_defined"] for c in counts),
                   full_money_checks=sum(c["cash_defined"] for c in counts),
                   log_identities=sum(v["log_identity"] is True for r in proofs.values() for v in r),
                   minimum=area["minimum"])
    return dict(example=cases["chapter"], cases=cases, rejected=rejected(), summary=summary,
                simplex=area, transfers=radii, identities=proofs, r75_checks=checks)


def main(root, dest):
    from report import figure, section

    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise FileExistsError("нужен пустой или новый каталог")
    results = evaluate(root)
    text = section(results)
    svg = figure(results)
    dest.mkdir(parents=True, exist_ok=True)
    for name, obj in results.items():
        data = json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2)
        (dest/f"{name}.json").write_text(data+"\n", encoding="utf-8", newline="\n")
    for name, body in [("section.md", text), ("figure.svg", svg)]:
        (dest/name).write_text(body.rstrip()+"\n", encoding="utf-8", newline="\n")
    lines = [f"{digest(path)}  {path.name}\n" for path in sorted(dest.iterdir())]
    (dest/"sha256.txt").write_text("".join(lines), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
