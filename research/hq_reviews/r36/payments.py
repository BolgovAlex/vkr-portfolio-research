"""Terra B передает извещение в Sol 2 только на трех искусственных правах"""
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))

from research.hq_reviews.r35.fixtures import encode
from research.hq_reviews.r35.results.terra_b.notice import provide
from research.hq_reviews.r35.results.sol_2 import settlement
from research.hq_reviews.r35.results.sol_2.run import repeated_payment
from research.hq_reviews.r36.cash import ROOT, Z, W, S, Q, digest, rows, index, require, emit, text


def run(out):
    demo = json.loads((ROOT/Z/"inputs/synthetic.json").read_bytes())
    source = index(rows(W/"notices.csv"),("model",))
    control = index(rows(S/"balances.csv"),("model",))
    require(demo==settlement.load_demo() and len(demo["cases"])==len(control)==len(source)==3,"fixtures")
    results = []
    for case in demo["cases"]:
        right = case["right"]
        m = right["model"]
        ref = control[m,]
        issued = source[m,]
        pin = case["notice_sha256"]
        require(pin==issued["notice_sha256"]==ref["notice_sha256"]==digest(encode(case["notice"])),m)
        result = settlement.check(case,provide)
        opening,closing = result["before"],result["after"]
        require(result["status"]==issued["status"]==ref["status"]=="PASS" and
                result["scope"]==issued["scope"]==ref["scope"]=="SYNTHETIC" and
                result["authorization"]==issued["authorization"]==ref["authorization"]=="NOT_GRANTED",m)
        require(all(issued[k]==v for k,v in result["payment"].items()) and
                opening["sha256"]==ref["before_sha256"] and closing["sha256"]==ref["after_sha256"],m,"binding")
        amount = Q(right["amount_usd"])
        before,after = Q(opening["cash"]),Q(closing["cash"])
        require(before==100 and after==before+amount and amount==Q(ref["paid_amount_usd"]) and
                before==Q(ref["cash_before_usd"]) and after==Q(ref["cash_after_usd"]) and
                Q(ref["nav_before_usd"])==Q(ref["nav_after_usd"])==after and len(opening["rights"])==1 and
                Q(opening["rights"][0]["amount"])==amount and not closing["rights"] and
                not opening["paid_rights"] and closing["paid_rights"]==((right["security_id"],right["origin"]),),m)
        def modified(field,value):
            def variant(*args):
                answer = provide(*args)
                answer["payment"][field] = value
                return answer
            return settlement.check(case,variant)
        failures = {
            "missing":settlement.check(dict(case,notice=None),provide),
            "repeated":repeated_payment(demo,result),
            "wrong_amount":modified("amount_usd",text(amount+1)),
            "wrong_date":modified("date","2020-03-02"),
            "wrong_key":modified("security_id","TEST.OTHER"),
        }
        for kind,bad in failures.items():
            status = "UNKNOWN" if kind=="missing" else "STOP"
            require(bad["status"]==status and bad["before"]==bad["after"]==opening and
                    "payment" not in bad and bad["reason"],m,kind)
        results.append(dict(model=m,scope=result["scope"],synthetic_usd=text(amount),cash_before=text(before),
                      cash_after=text(after),rights_after=0,nav_change_usd=text(after-before-amount),
                      payments=len(closing["paid_rights"]),**{k:v["reason"] for k,v in failures.items()},
                      real_fe="UNRESOLVED",authorization="NOT_GRANTED"))
    emit(out/"payments.csv",results)
    print("MATCH 3 paired synthetic payments, 15 unchanged states after refusals, no real payments")


if __name__=="__main__":
    run(Path(sys.argv[1]))
