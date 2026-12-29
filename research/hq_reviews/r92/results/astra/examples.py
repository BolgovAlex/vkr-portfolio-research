"""Граничные проверки на отдельном срезе. Без подачи и без связи со следующим днем"""

from copy import deepcopy
from math import gcd, lcm

import decision as d


def balance(req, stock, nav):
    copy = deepcopy(req)
    marks = {sid: copy["marks_cents"][sid] for sid in stock}
    cash = nav - sum(n * marks[sid] * 10_000 for sid, n in stock.items())
    copy["account"].update(stock=stock, cash_micro=cash, nav_micro=nav, marks_cents=marks)
    return copy


def boundaries(req):
    # Для H на 31.01.2019 первый активный код на потолке, пятый на нижней границе
    first, fifth = req["active"][0], req["active"][4]
    p, q = (req["marks_cents"][k] * 10_000 for k in (first, fifth))
    # При покупке четырех потолков из кассы N=(10+4f)1000p
    nav = 100_012 * 1_000 * p // 10_000
    yield "CELL_EXACT", balance(req, {}, nav)
    # Дополнительная продажа на q сохраняет точную цель при добавке fq к N
    yield "CELL_SPLIT", balance(req, {fifth: 1}, nav + 3*q // 10_000)
    yield "CAP_SELL", balance(req, {first: 2_000}, 100_000_000_000)
    # Две исходные доли со знаменателем 2^18 точно представимы в обеих арифметиках
    unit = lcm(p // gcd(p, 26_212), q // gcd(q, 1_364))
    stock = {first: 26_212 * unit // p, fifth: 1_364 * unit // q}
    yield "STRICT_HOLD", balance(req, stock, 2**18 * unit)


def checks(req, answer):
    sid = req["active"][0]
    for name, sample in boundaries(req):
        proposal = d.process(sample)
        result = d.verify(sample, proposal) if proposal["status"] == "OK" else proposal
        yield dict(case=name, signal=req["signal"], model=req["model"], security_id=sid,
                   nav_micro=sample["account"]["nav_micro"], stock=sample["account"]["stock"],
                   status=result["status"], issues=result.get("issues", []),
                   target=proposal.get("targets", {}).get(sid))
    for name in ("SWAP_ID_PRICE", "OLD_MARK", "ACCOUNT_TRANSFER", "BAD_PROOF", "MISSING_MODE"):
        sample = deepcopy(req)
        evidence = deepcopy(answer)
        if name == "SWAP_ID_PRICE":
            # Перестановка пар (код, цена) между столбцами при сохранении словаря отметок
            order = sample["active"]
            order[0], order[1] = order[1], order[0]
            sample["forecast"]["ids"] = order.copy()
            result = d.process(sample)
        elif name == "OLD_MARK":
            book = sample["account"]
            book["marks_cents"][sid] = 1000
            book["cash_micro"] -= (1000-sample["marks_cents"][sid]) * 10_000 * book["stock"][sid]
            result = d.process(sample)
        else:
            if name == "ACCOUNT_TRANSFER":
                sample["account"]["cash_micro"] += 1
                sample["account"]["nav_micro"] += 1
                evidence["request_sha256"] = d.kit.digest(sample)
            elif name == "BAD_PROOF":
                evidence["proof"]["once/binary64"]["margins"][0] = "0"
            else:
                del evidence["proof"]["once/binary64"]
            result = d.verify(sample, evidence)
        yield dict(case=name, signal=req["signal"], model=req["model"], status=result["status"],
                   issues=result.get("issues", []))
