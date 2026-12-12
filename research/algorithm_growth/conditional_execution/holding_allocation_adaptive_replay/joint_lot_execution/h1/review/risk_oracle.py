"""Independent pretrade risk states checked against fixed M05 methods."""
from decimal import Decimal as D, localcontext

import numpy as np
from threadpoolctl import threadpool_limits

from oracle import FEE
from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution import run
from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.test_joint import PROFILE


def states_from_ledger(held, prices, nav, cash, orders):
    masks = {"all_fills": {-1,1}, "no_sales": {1}, "no_buys": {-1}, "no_fills": set()}
    out = {}
    for label, permit_signs in masks.items():
        surviving = [order for order in orders if (1 if order[1]>0 else -1) in permit_signs]
        fees = sum(abs(q)*l*FEE for _,q,l in surviving)
        execution_delta_to_mark = sum(q*(p-prices[key]) for key,q,p in surviving)
        risk_nav = nav - fees - execution_delta_to_mark
        risk_cash = cash - sum(q*l*(1+FEE) for _,q,l in surviving if q > 0)
        exposures = dict(held)
        for key, q, _ in surviving:
            exposures[key] = exposures.get(key,D(0)) + q
        assert min(exposures.values(),default=D(0))>=0
        out[label] = {"weights": {i: float(q*prices[i]/risk_nav) for i,q in exposures.items() if q},
                      "nav_after_marked_cost": risk_nav,"settled_cash_after": risk_cash}
    return out


if __name__ == "__main__":
    with localcontext() as ctx, threadpool_limits(limits=1):
        ctx.prec=40
        ids = ("A","B")
        old = {"A": D(2), "B":D(1)}
        nav,cash,band = D(100000),D(99700),D(".05")
        prices = dict.fromkeys(ids,D(100))
        orders = (("A",D(-1),D(95)),("B",D(2),D(105)))
        new = {"A":D(1),"B":D(3)}
        target = {key: (q+D("1e-20"))*prices[key]/nav for key,q in new.items()}
        for compiler in (run.GATE.replay.nominal_orders,run.GATE.replay.independent_orders):
            assert tuple(compiler(target,prices,old,nav,cash,FEE,band))==orders
        projections = states_from_ledger(old,prices,nav,cash,orders)
        assert projections == run.GATE.projected(old,prices,nav,cash,orders,FEE)
        cfg = {"max_equity_fraction":.2,"max_name_fraction":.2}
        for path_count,independent in [(768,False),(4096,True)]:
            measures = run.GATE.assess(np.zeros((path_count,2,len(ids))),ids,np.zeros((2,2)),projections,PROFILE)
            assert run.GATE.all_admissible(measures,PROFILE,cfg,independent)
        assert projections["all_fills"]["settled_cash_after"] == cash - D("210.063")
        assert projections["all_fills"]["nav_after_marked_cost"] == D("99984.9085")
        print("Два генератора, четыре состояния, 768/4096 искусственных путей, касса без расчетной продажи: OK")
