"""Вымышленные проверочные данные. Никаких рыночных входов, новых команд и путей"""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import frames_common as fc


def sample(name):
    file = fc.HQ / "r75/results" / name / "output/example.json"
    return json.loads(file.read_bytes())["request"]


class PriceCheck(unittest.TestCase):
    def test_signal(self):
        request = sample("sol_1")
        original = deepcopy(request)
        model = fc.service("r75","sol_1")
        expected = fc.checked(model,request)
        work,check,unknown = fc.decision_prices(request)
        self.assertEqual(original,request)
        self.assertEqual(unknown,[])
        self.assertEqual(check,expected["check_request"])
        self.assertEqual(work,expected["working_marks"])
        fc.checked(fc.service("r74","sol_1"),check)
        changed = deepcopy(request)
        changed["projected"]["SYNTHETIC_01"]["cents"] += 1
        work,check,unknown = fc.decision_prices(changed)
        fc.checked(fc.service("r74","sol_1"),check,"STOP")
        changed["projected"]["SYNTHETIC_01"]["nominal_cents"] += 1
        with self.assertRaisesRegex(ValueError,"MARK_BASIS"):
            fc.decision_prices(changed)

    def test_isolated_signal(self):
        from types import SimpleNamespace
        request = sample("sol_1")
        layer = fc.Layer()
        rows = request["marks"]
        day = request["signal"]
        projections = {}
        for r in rows:
            sid = r["security_id"]
            scenario = request["projected"][sid]
            raw = dict(signal=day,date=day,security_id=sid,phase="signal")
            if scenario is None:
                raw.update(status="UNKNOWN",source_cents="",m0_cents="",m1_cents="",m2_cents="")
            else:
                price = scenario["nominal_cents"]
                raw.update(status="OK",source_cents=str(price),m0_cents=str(scenario["cents"]),
                           m1_cents=str(price),m2_cents=str(price))
            projections["signal",sid] = raw
        data = SimpleNamespace(marks=lambda when: deepcopy(rows))
        log = []
        scoped = layer.before(data,request["account"],("0","5/4"),projections,log.append)
        reference = fc.checked(fc.service("r75","sol_1"),request)
        self.assertEqual(reference["working_marks"],scoped.marks(day))
        self.assertEqual(len(log),len(rows)+1)
        self.assertEqual(request,sample("sol_1"))
        with self.assertRaises(KeyError):
            scoped.marks("2020-12-30")


    def test_isolated_quote(self):
        from types import SimpleNamespace
        request = sample("sol_4")
        signal,day = request["signal"],request["date"]
        quote = request["closes"][0]
        sid = quote["security_id"]
        layer = fc.Layer()
        projections = {(phase,sid):dict(phase=phase,signal=signal,date=day,security_id=sid,
            status="OK",source_cents="10000",m0_cents="10500",m1_cents="9800",m2_cents="10000")
            for phase in ("close","execution")}
        services = fc.b.Services()
        # Остановить пример на одном вызове цены, без начисления и перехода счета
        class Matched(Exception):
            pass
        def single(start,orders,actions,prices):
            price_process = services.parts["sol_4"]
            helper = price_process.__globals__["close_cents"]
            for kind in ("closes","execution"):
                key = "/".join([kind,signal,day,sid])
                self.assertEqual(helper(prices[kind][0],key),10500)
                self.assertRaises(ValueError,helper,dict(prices[kind][0],reason="CHANGED"),key)
            raise Matched()
        services.step = single
        def pieces(a,b):
            return {},dict(closes=request["closes"],execution=request["execution"],settlement=[])
        data = SimpleNamespace(services=services,grid={signal:([day],{})},days=[day],slices=pieces)
        with self.assertRaises(Matched):
            layer.close(data,(signal,day),dict(model="B",stock={}),[],("0","21/20"),projections,
                        None,lambda r:None)
        self.assertEqual(request,sample("sol_4"))
        with self.assertRaisesRegex(ValueError,"PROJECTION_ID"):
            projections["close",sid]["phase"]="execution"
            layer.close(data,(signal,day),dict(model="B",stock={}),[],("0","21/20"),projections,
                        None,lambda r:None)


if __name__=="__main__":
    unittest.main()
