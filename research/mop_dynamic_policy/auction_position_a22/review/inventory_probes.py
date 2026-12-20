"""Review A22 against the independent reconstruction and dated mutations."""
from fractions import Fraction
import importlib.util
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import independent as ref


def module(path):
    spec = importlib.util.spec_from_file_location("author_inventory", path)
    result = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = result
    spec.loader.exec_module(result)
    return result


def probe(candidate):
    d0,d1,d2,d3,d4,d5 = (f"2020-01-0{x}" for x in range(1,7))
    days = [d1,d2,d3,d4,d5]
    basis = {d: (1,"verified") for d in days}

    def order(trade, q, *, fill=None, vol=1000000, release=None):
        return dict(year=2020, book="synthetic", security_id="CUSIP.TEST", signal=d0, execution=trade,
                    signed_order=q, archived_fill=q if fill is None else fill, lag_volume=vol,
                    execution_volume=vol, delivery=release)

    def run(rows, plan=basis):
        return candidate.run_chain(rows, days, plan, Fraction(0), "lag", 1)

    ans = run([order(d1,-7),order(d2,3, release=d3),order(d4,-2)])
    ref.must([r["mechanical_after"] for r in ans] == [(-7,-7),(-7,-7),(-6,-6)], "negative not preserved")
    ref.must([r["control_fill"] for r in ans] == [(0,0),(3,3),(-2,-2)] and
             ans[2]["exact_prefix_min"] == -7, "control or exact minimum")
    print("PASS zero opening, late purchase does not repair first violation, negative mechanical retained")

    for first in (order(d1,10,vol=0,release=d2), order(d1,10,fill=0,vol=None,release=d2)):
        ans = run([first,order(d3,-4)])
        ref.must(ans[0]["conditional_quantity"] == (0,0) and ans[1]["sale_shortfall"] == (4,4),
                 "canceled purchase")
        ref.must(ans[0]["exact"] and ans[1]["exact"], "zero known should not imply unknown")
    print("PASS observed zero volume and archived refusal cancel purchases independently")

    ans = run([order(d1,3,release=d4),order(d2,-4),order(d5,-2)], {**basis,d3:(2,"split")})
    ref.must(ans[1]["control_before"] == (0,0) and ans[1]["sale_shortfall"] == (4,4),
             "pending admitted before delivery")
    ref.must(ans[2]["control_before"] == (6,6) and ans[2]["control_after"] == (4,4),
             "split not applied to pending purchase")
    ref.must(ans[2]["mechanical_before"] == (-2,-2) and ans[2]["mechanical_after"] == (-4,-4),
             "split erased previous negative inventory")
    print("PASS confirmed split changes pending and settled basis, sale before delivery remains blocked")

    ans = run([order(d1,3,release=d2),order(d3,-1)], {**basis,d2:(None,"missing split")})
    ref.must(not ans[1]["exact"] and ans[1]["gap_date"] == d2 and
             ans[1]["mechanical_after"] == (None,None) and ans[1]["control_after"][0] == 0,
             "unproven split incorrectly numerical")
    print("PASS unproven basis stops exact chain and keeps unbounded mechanical interval")

    ans = run([order(d1,5,vol=None,release=d2),order(d3,-4),order(d4,-9)])
    ref.must(ans[0]["gap_date"] == d1 and ans[1]["mechanical_after"] == (-4,1) and
             ans[1]["control_fill"] == (-4,0) and ans[1]["sale_shortfall"] == (0,4), "unknown size bounds")
    ref.must(ans[2]["mechanical_after"] == (-13,-8) and ans[2]["control_after"] == (0,0) and
             not ans[2]["exact"], "false restart after interval collapse")
    print("PASS unknown auction bounds, no restart after known zero in the controlled balance")

    ans = run([order(d1,3,release=None),order(d2,-4)])
    ref.must(not ans[0]["exact"] and ans[0]["gap_reason"] == "unknown_delivery" and
             ans[1]["mechanical_before"] == (0,3) and ans[1]["sale_shortfall"] == (1,4),
             "unknown delivery misclassified")
    print("PASS unproven delivery cannot add known holdings")
    for direction in (8, -9):
        try:
            candidate.conditional_quantity(7, direction, 100000, 1)
        except ValueError:
            pass
        else:
            raise ValueError("archive sign or size mutation was accepted")
    print("PASS mismatched archive signs and quantities rejected")
