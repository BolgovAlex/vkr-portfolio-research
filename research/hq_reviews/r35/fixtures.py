"""Искусственные примеры приема платежа между сессиями. Связи с рыночными записями нет"""
from hashlib import sha256
import json
from pathlib import Path
import sys


def encode(value):
    return (json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(",",":"))+"\n").encode()


def make():
    cases = []
    for model,amount in [("H","12.5"),("B","0"),("M","7.25")]:
        right = dict(scope="SYNTHETIC",model=model,security_id="TEST.RIGHT."+model,
                     origin="2020-02-20",planned="2020-03-01",amount_usd=amount)
        notice = dict(right,kind="TEST_PAYMENT",paid_date=right["planned"],reference="TEST.REF."+model)
        pin = sha256(encode(notice)).hexdigest()
        cases.append(dict(right=right,notice=notice,notice_sha256=pin))
    return dict(scope="SYNTHETIC",start="2020-02-28",session="2020-03-02",opening_cash_usd="100",
                positions=[],orders=[],authorization="NOT_GRANTED",cases=cases)


if __name__=="__main__":
    (Path(sys.argv[1])/"synthetic.json").write_bytes(encode(make()))
    print("MATCH 3 synthetic fixtures, no market payment record")
