"""Учебные входы и испытания передачи. Нет цен или кодов рынка"""

from copy import deepcopy
from fractions import Fraction as Q
from pathlib import Path
from tempfile import TemporaryDirectory

import adapter as ad


def read_year(root, year, kernel):
    ad.check(year in ad.YEARS, year, "year")
    source = ad.R82+f"/shared/synthetic_{year}.json"
    ad.checked(root, source, ad.inventory()[source])
    data = kernel.common.read_json(root/source)
    ad.check(data["year"] == year and data["label"] == "SYNTHETIC", year, "synthetic input")
    return data


def incoming(signals, key):
    """Аналитическое состояние на сигнале из предыдущих ручных целей при постоянных 10 USD"""
    previous = sorted(s for s in signals if s < key)
    months = len(previous)
    if not months:
        return {}, 100_000_000_000, 100_000_000_000, 0
    last = signals[previous[-1]]["targets"]
    held = {code: r["shares"] for code, r in last.items() if r["shares"] > 0}
    ad.check(sorted(held.values()) == list(range(1, 17)), key, "artificial quantities")
    # За первое окно было 136 покупок, затем по 16 акций в каждую сторону
    fees = (136+32*(months-1))*3000
    # Последнее право 16 × 0,25 еще не в кассе, права на выбывшую акцию уже погашены
    earned = months*4_000_000+(months-1)*125_000
    nav = 100_000_000_000+earned-fees
    rights = 4_000_000
    cash = nav-rights-sum(held.values())*10_000_000
    return held, nav, cash, rights


def request(data, signal, model, kernel) -> dict:
    year, signals = data["year"], data["signals"]
    ad.check(data["label"] == "SYNTHETIC" and year in ad.YEARS, year, "synthetic label")
    entry = signals[signal]
    doc = ad.teaching_document(data["template"], entry["active"], signal, model)
    held, nav, cash, rights = incoming(signals, signal)
    state = dict(model=model, signal=signal, nav_usd=format(Q(nav, 10**6), ".6f"),
                 settled_usd=format(Q(cash, 10**6), ".6f"), unsettled_usd="0.000000",
                 rights_usd=format(Q(rights, 10**6), ".6f"))
    holdings, quotes = [], []
    ordered = doc["ids"]+sorted(set(held)-set(doc["ids"]))
    for code in ordered:
        mark = format(Q(entry["marks_cents"][code], 100), ".2f")
        holdings.append(dict(model=model, signal=signal, security_id=code,
                             held_shares=str(held.get(code, 0)), mark_usd=mark))
        quotes.append(dict(signal=signal, security_id=code, active=str(int(code in doc["ids"])),
                           signal_at_utc=signal+"T23:00:00+00:00", next_session=entry["next_session"],
                           mark_usd=mark))
    matrices = kernel.scenarios.matrices((model, signal), doc)
    hashes = {mode: r["sha256"] for mode, r in matrices.items()}
    return dict(op="stage", model=model, signal=signal, year=year, date=signal, synthetic=True,
                state=state, holdings=holdings, quotes=quotes, forecast=doc, matrix_sha256=hashes)


def cut(data, signal, model):
    # Физически отделяем учебные входы до решения от будущих и от соседней книги
    partial = {field: deepcopy(data[field]) for field in ("year", "label", "template")}
    partial["signals"] = {s: deepcopy(v) for s, v in data["signals"].items() if s <= signal}
    del partial["signals"][signal]["targets"]
    other = "B" if model == "H" else "H"
    del partial["template"]["forecasts"][ad.METHODS[other]]
    return partial


def refusal(req, response, test, expected="STOP") -> dict:
    key = f"{req['year']}/{req['signal']}/{req['model']}"
    ad.check(set(response) == {"status", "issues"} and response["status"] == expected
             and response["issues"] and all(e["reason"] and e["key"] for e in response["issues"]),
             key, test)
    return dict(year=req["year"], signal=req["signal"], model=req["model"], phase=req["op"],
                test=test, scope="one model at one signal", **response)


def stage_check(req, old):
    """Каталог не существует до вызова. Передаются байты программы R66, но не управление"""
    original = deepcopy(req)
    key = req["year"], req["signal"], req["model"]
    with TemporaryDirectory() as temp:
        path = Path(temp)/"stage"
        response = ad.process(req, path)
        ad.check(response["status"] == "OK", "/".join(key), str(response.get("issues", [])))
        actual = {p.relative_to(path).as_posix(): ad.digest(p.read_bytes())
                  for p in path.rglob("*") if p.is_file()}
        pin = actual["plan.json"]
        ad.check(response == dict(status="OK", argv=["-I", "-B", "-S", "solve.py", pin],
                                  cwd=".", files=actual), "/".join(key), "packaging")
        task = old.kernel.task.read_task(path, pin)
        ad.check(task.key == (req["model"], req["signal"]) and task.ids == req["forecast"]["ids"]
                 and task.source["matrix_sha256"] == req["matrix_sha256"] and req == original,
                 "/".join(key), "read back")
        verify = dict(req, op="verify")
        refused = refusal(verify, ad.process(verify, path), "missing_evidence")
        ad.check(refused["issues"][0]["reason"] == "NO_EXECUTION", "/".join(key), "verify")
    return response, refused


def bad_requests(req, kernel):
    # Согласованная замена кода не меняет ни размер, ни числовые хеши матриц
    r = deepcopy(req)
    r["forecast"]["ids"][0] = r["quotes"][0]["security_id"] = r["holdings"][0]["security_id"] = "CUSIP.ZZ9999999"
    yield "other_code", r, "STOP"
    r = deepcopy(req)
    ranks = r["forecast"]["ranks"]
    ranks[0][0] = ranks[1][0]
    yield "duplicate_rank", r, "STOP"
    # Более сильная подмена сохраняет перестановку рангов, а числовые хеши пересчитаны
    r = deepcopy(req)
    ranks = r["forecast"]["ranks"]
    ranks[0][0], ranks[1][0] = ranks[1][0], ranks[0][0]
    altered = kernel.scenarios.matrices((req["model"], req["signal"]), r["forecast"])
    r["matrix_sha256"] = {m: a["sha256"] for m, a in altered.items()}
    yield "rank_permutation_rehashed", r, "STOP"
    yield "not_synthetic", dict(req, synthetic=False), "STOP"
    yield "other_year", dict(req, year=next(y for y in ad.YEARS if y != req["year"])), "STOP"
    yield "missing_forecast", {k: v for k, v in req.items() if k != "forecast"}, "UNKNOWN"
    yield "amount", dict(req, state=dict(req["state"], nav_usd="1.00")), "STOP"


def demonstrate(root):
    old = ad.program(root)
    windows = ad.schedule(root)
    records, checks, refusals = [], [], []
    for case, year in enumerate(ad.YEARS, 1):
        inputs = read_year(root, year, old.kernel)
        dates = [s for y, s in windows if y == year]
        ad.check(sorted(inputs["signals"]) == dates, year, "signal set")
        for model in ad.METHODS:
            for signal in dates:
                req = request(cut(inputs, signal, model), signal, model, old.kernel)
                ad.check(req == request(inputs, signal, model, old.kernel), signal, "future dependency")
                response, failed = stage_check(req, old)
                refusals.append(failed)
                checks.append(dict(year=year, signal=signal, model=model, holding_rows=len(req["holdings"]),
                                   next_session=windows[year, signal]["next_session"],
                                   nav_usd=req["state"]["nav_usd"], settled_usd=req["state"]["settled_usd"],
                                   rights_usd=req["state"]["rights_usd"], isolated=True, stage=response["status"],
                                   plan_sha256=response["files"]["plan.json"], verify=failed["status"]))
                records.append(dict(case=case, model=model, op="stage", request=req, response=response))
                with TemporaryDirectory() as temp:
                    target = Path(temp)/"rejected"
                    for label, bad, status in bad_requests(req, old.kernel):
                        refusals.append(refusal(bad, ad.process(bad, target), label, status))
                        ad.check(not target.exists(), signal, "partial result")
    ad.check(len({r["plan_sha256"] for r in checks}) == len(checks) == 48, "plans", "book isolation")
    return records, checks, refusals
