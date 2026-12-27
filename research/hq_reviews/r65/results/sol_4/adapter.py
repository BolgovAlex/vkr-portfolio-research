"""Статическая чувствительность закрепленных исполнений к общей цене каждого ключа"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
PACKAGES = "research/hq_reviews/r63/results/sol_3/output/packages.csv"
SETTLEMENTS = "research/hq_reviews/r25/results/terra_b/final/settlements.csv"


def local(name):
    spec = spec_from_file_location(f"r65_sol4_{name}", HERE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


inputs = local("inputs")
single = local("single")


def funding_tables(checks):
    limits, coefficients = [], []
    for check in checks:
        rates = check["rates"]
        buys = sum(value for key, value in rates.items() if key.endswith("/buy"))
        sales = sum(value for key, value in rates.items() if key.endswith("/sell"))
        common = {field: check[field] for field in ("id", "model", "signal", "date", "phase", "slack_micro")}
        limits.append({**common, "paid_buy_micro_per_bp": buys, "released_sale_micro_per_bp": sales,
                       "uniform_micro_per_bp": buys + sales, "keys": len(rates)})
        for key, coefficient in sorted(rates.items()):
            coefficients.append({**common, "key": key, "loss_micro_per_bp": coefficient})
    return {"funding_constraints.csv": single.exact_rows(limits),
            "funding_exposures.csv": single.exact_rows(coefficients)}


def analyze(folder, fixed):
    """Использует только переданные портфельные таблицы и два закрепленных справочника"""
    source = inputs.read_problem(Path(folder), Path(fixed), REPO / PACKAGES, REPO / SETTLEMENTS)
    if source["status"] != "OK":
        nav = source["nav"]
        rows = [{"pair": f"{left}-{right}", "initial_gap_micro": nav[left] - nav[right]
                 if left in nav and right in nav else None, "single_status": "UNKNOWN", "joint_status": "UNKNOWN"}
                for left, right in single.PAIRS]
        return {"status": source["status"], "issues": source["issues"], "rows": rows,
                "summary": {"inputs": source["summary"]}, "tables": {}}

    groups, checks, nav = (source[name] for name in ("groups", "checks", "nav"))
    isolated = single.single_stress(groups, checks, nav)
    common = single.uniform_stress(groups, checks, nav)
    joint = local("joint").joint_stress(groups, checks, nav)
    rows = []
    issues = []
    for left, right in single.PAIRS:
        pair = f"{left}-{right}"
        joint_result = joint["summary"][pair]
        rows.append({"pair": pair, "initial_gap_micro": nav[left] - nav[right],
                     "single_status": isolated["summary"][pair]["single_status"], "joint_status": joint_result["joint_status"]})
        if joint_result["joint_status"] == "UNKNOWN":
            issues.append({"key": f"joint/{pair}", "reason": "JOINT_THRESHOLD_UNCERTIFIED"})
    return {
        "status": "UNKNOWN" if issues else "OK", "issues": issues, "rows": rows,
        "summary": {
            "inputs": single.exact_rows([source["summary"]])[0], "ending_nav_micro": nav,
            "single": isolated["summary"], "joint": joint["summary"], "uniform": common["summary"],
        },
        "tables": {**funding_tables(checks), **isolated["rows"], **joint["rows"], **common["rows"]},
    }
