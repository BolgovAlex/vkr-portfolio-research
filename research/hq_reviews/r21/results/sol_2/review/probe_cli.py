"""Индивидуальные CLI-пробы учета R21 в отдельном временном каталоге."""
import csv
from fractions import Fraction as F
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from independent import (MODULE, INIT, SIGNAL, END, ENTITLE, PAY, TRADE, keyed, positions,
                         insist, read_output, csv_rows)

MONEY = ("settled", "unsettled", "rights", "equity", "nav")
PG, VZ = "CUSIP.704326107", "CUSIP.92343V104"
BOOKS = ("H", "B", "M")


def cmd(path, *args):
    return subprocess.run([sys.executable, "-I", "-B", str(path), *map(str, args)],
                          capture_output=True, text=True)


def ready(result, label):
    insist(result.returncode == 0, (label, result.stdout, result.stderr))


def negative(result, label):
    insist(result.returncode != 0, (label, result.stdout, result.stderr))


def get(path):
    return csv_rows(path.read_bytes())


def mutate(path, f):
    before = get(path)
    with path.open(newline="", encoding="utf-8", mode="w") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(before[0]))
        writer.writeheader()
        writer.writerows(f(before))


def selected(rows, **lookup):
    found, = (r for r in rows if all(r.get(k) == v for k, v in lookup.items()))
    return found


def update(rows, lookup, **values):
    selected(rows, **lookup).update(values)
    return rows


def delete(rows, **lookup):
    target = selected(rows, **lookup)
    return [r for r in rows if r is not target]


def verify_layout(prefix):
    dates = [r["date"] for r in get(prefix/"calendar.csv")]
    insist(len(dates) == 22 and min(dates) == INIT and max(dates) == SIGNAL and END not in dates, dates)
    for name, date_field in (("archive_fills.csv", "execution"), ("expected_cost.csv", "execution"),
                             ("all_events.csv", "date"), ("closes.csv", "date")):
        data = get(prefix/name)
        insist(all(r[date_field] <= SIGNAL for r in data), (name, "future carries an outcome"))
    insist({r["signal"] for r in get(prefix/"marks.csv")} == {INIT, SIGNAL}, "both known signals")
    planned = {(r["origin"], r["security_id"]): r["scheduled_date"] for r in get(prefix/"planned_dates.csv")}
    insist(planned["2020-01-09", VZ] == END and planned[SIGNAL, PG] == "2020-02-20", planned)


def scenario(work, name, source, runner, alter, success=True):
    inputs = work/(name + "-input")
    result = work/(name + "-output")
    shutil.copytree(source, inputs)
    alter(inputs)
    invocation = cmd(runner, inputs, result)
    (ready if success else negative)(invocation, name)
    return inputs, result


def same(left, right, detail):
    insist(left == right, detail)


def diagnostic(path, status, **parts):
    record = json.loads((path/"diagnostic.json").read_bytes())
    # Поддержать одну запись или контейнер независимых остановок
    if isinstance(record, dict):
        record = record.get("diagnostics", record.get("issues", record.get("failures", [record])))
    insist(any(r.get("status") == status and all(r.get("key", {}).get(k) == v for k, v in parts.items())
               for r in record), (status, parts, record))


def audit(runner, input_dir, output_dir):
    shim = r"""
import json
from pathlib import Path
import runpy
import sys

entry, folder, output = sys.argv[1:]
input_root = Path(folder).resolve()
out_root = Path(output).parent.resolve()
read = set()
created = set()
def hook(event, args):
    if event != 'open' or not isinstance(args[0], (bytes, str)):
        return
    name, mode, flags = args
    if isinstance(name, bytes):
        name = name.decode()
    obj = Path(name)
    if obj.suffix not in ('.csv', '.json'):
        return
    obj = obj.resolve()
    writing = mode is not None and any(x in mode for x in ('w', 'x', 'a', '+'))
    # os.fdopen / низкоуровневый open передает flags вместо режима
    writing = writing or (flags & 3) != 0
    if writing:
        created.add(obj)
        return
    if obj.is_relative_to(input_root):
        read.add(obj.name)
        return
    if obj not in created:
        raise AssertionError(('unauthorized input read', str(obj)))
sys.addaudithook(hook)
sys.argv = [entry, folder, output]
try:
    runpy.run_path(entry, run_name='__main__')
except SystemExit as exc:
    if exc.code not in (0, None):
        raise
print(json.dumps(sorted(read)))
"""
    result = subprocess.run([sys.executable, "-I", "-B", "-c", shim, str(runner), str(input_dir), str(output_dir)],
                            capture_output=True, text=True)
    ready(result, "audited reads")
    read = json.loads(result.stdout.splitlines()[-1])
    same(read, ["all_events.csv", "archive_fills.csv", "calendar.csv", "closes.csv", "expected_cost.csv", "marks.csv"],
         ("input allowlist", read))


def prove_past(work, module, full_dir, prefix_dir, full_out, prefix_out):
    daily, states, holdings, rights = read_output(full_out)
    sd, ss, sh, sr = read_output(prefix_out)
    same((sd, ss, sh, sr), ({k: v for k, v in daily.items() if k[1] <= SIGNAL}, states, holdings, rights), "prefix")
    insist(len(sd) == 66 and len(ss) == 6 and len(sh) == 106 and len(sr) == 9, "prefix dimensions")
    verify_layout(prefix_dir)
    print("PASS физический префикс 66 строк и совпадение обоих сигналов, 9 открытых требований")

    trap = work/"audit-input"
    shutil.copytree(prefix_dir, trap)
    for file in ("expected_daily.csv", "balances.csv", "instruments.csv", "archive_orders.csv"):
        (trap/file).write_text("недопустимый вход", encoding="utf-8")
    audit(module/"run.py", trap, work/"audit-output")
    print("PASS реальные чтения ограничены шестью входными CSV")

    old = module.parents[2]/"r20/results/sol_2/run.py"
    source = r"""
import json, runpy, sys
from pathlib import Path
scope = runpy.run_path(sys.argv[1])
try:
    scope['read_calendar'](Path(sys.argv[2]))
except scope['Rejected'] as exc:
    print(json.dumps(exc.detail))
    raise SystemExit(1)
"""
    r = subprocess.run([sys.executable, "-I", "-B", "-c", source, str(old), str(prefix_dir)], capture_output=True, text=True)
    negative(r, "R20 incomplete calendar rejection")
    rejection = json.loads(r.stdout)
    insist(rejection["status"] == "UNKNOWN" and rejection["reason"] in
           ("missing_required_session", "incomplete_calendar") and rejection["key"].get("date") == END, rejection)
    print("PASS неизмененный загрузчик R20 отверг 22-дневный календарь")

    raw = keyed(get(full_dir/"archive_fills.csv"), TRADE, lambda r: (int(r["archived_fill"]), F(r["fill_price_usd"])))
    units = {b: positions(raw, b, END) for b in BOOKS}
    candidates = [r["security_id"] for r in get(full_dir/"closes.csv") if r["date"] == END and
                  sum(b[r["security_id"]] > 0 for b in units.values()) == 1]
    sid = min(candidates or [x for x in units["H"]])
    selected_mark = selected(get(full_dir/"closes.csv"), date=END, security_id=sid)
    def final_mark(folder):
        mutate(folder/"closes.csv", lambda rows: update(rows, {"date": END, "security_id": sid},
               close_usd=str(F(selected_mark["close_usd"]) + F(1, 1000000))))
    _, changed = scenario(work, "final-mark", full_dir, module/"run.py", final_mark)
    nd, ns, nh, nr = read_output(changed)
    for (book, day), values in daily.items():
        delta = units[book][sid] * F(1, 1000000) if day == END else F(0)
        same(nd[book, day], (*values[:3], values[3] + delta, values[4] + delta), (book, day))
    same((ns, nh, nr), (states, holdings, rights), "day after signals")
    print("PASS подмена цены 03.02 меняет только зависимую переоценку")


def prove_disjoint(work, module, full_dir, full_out):
    daily, states, holdings, rights = read_output(full_out)
    def missing_h_fee(folder):
        mutate(folder/"expected_cost.csv", lambda rows: delete(rows, model="H", signal=SIGNAL,
               execution=END, security_id=PG))
    _, bad = scenario(work, "absent-fee", full_dir, module/"run.py", missing_h_fee, success=False)
    rd, rs, rh, rr = read_output(bad)
    diagnostic(bad, "UNKNOWN", model="H", execution=END, security_id=PG)
    same((rd, rs, rh, rr), ({k: v for k, v in daily.items() if k != ("H", END)}, states, holdings, rights),
         "last H deletion")
    print("PASS отсутствие комиссии блокирует только зависимое последнее закрытие H")

    def coherent(folder):
        for file in ("archive_fills.csv", "expected_cost.csv"):
            mutate(folder/file, lambda rows: delete(rows, model="H", signal=SIGNAL, execution=END, security_id=PG))
    new_in, new_out = scenario(work, "coherent", full_dir, module/"run.py", coherent)
    chk = cmd(module/"check.py", new_in, new_out)
    negative(chk, "independent archive orders")
    reported = chk.stderr + chk.stdout
    insist(all(x in reported for x in (PG, END, "archive_orders.csv")), reported)
    print("PASS отдельные архивные подачи обнаруживают согласованный пропуск исполнения и комиссии")

    def alias(data):
        (data/"archive_fills.csv").rename(data/"fills.csv")
        (data/"all_events.csv").rename(data/"events.csv")
    _, aliased = scenario(work, "aliases", full_dir, module/"run.py", alias)
    same(read_output(aliased), (daily, states, holdings, rights), "neighbor file aliases")
    print("PASS одноименные выходы Terra с общими заголовками подключаются напрямую")


def prove_late_bad_keys(work, module, full_dir, full_out):
    daily, states, holdings, rights = read_output(full_out)
    raw = keyed(get(full_dir/"archive_fills.csv"), TRADE, lambda r: (int(r["archived_fill"]), F(r["fill_price_usd"])))
    units = {b: positions(raw, b, END) for b in BOOKS}
    last = next(r for r in get(full_dir/"closes.csv") if r["date"] == END and
                0 < sum(v[r["security_id"]] > 0 for v in units.values()) < 3)
    sid = last["security_id"]
    def blank(data):
        mutate(data/"closes.csv", lambda rows: update(rows, {"date": END, "security_id": sid}, security_id=""))
    _, bad_sid = scenario(work, "close-no-cusip", full_dir, module/"run.py", blank, success=False)
    bd, bs, bh, br = read_output(bad_sid)
    kept = {k: v for k, v in daily.items() if k[1] < END or not units[k[0]][sid]}
    same((bd, bs, bh, br), (kept, states, holdings, rights), "known dates when one late key is incomplete")
    diagnostic(bad_sid, "UNKNOWN", date=END, security_id="")
    print("PASS пустой CUSIP последней оценки не стирает предшествующие состояния и независимое закрытие")

    def whitespace(data):
        mutate(data/"marks.csv", lambda rows: update(rows, {"signal": INIT, "security_id": "CUSIP.018802108"},
               security_id="CUSIP.018802108 "))
    _, bad_mark = scenario(work, "space-signal-cusip", full_dir, module/"run.py", whitespace, success=False)
    md, ms, mh, mr = read_output(bad_mark)
    same((md, ms, mh, mr), (daily, {k: v for k, v in states.items() if k[1] == SIGNAL},
                          {k: v for k, v in holdings.items() if k[1] == SIGNAL}, rights), "bad signal key")
    diagnostic(bad_mark, "STOP", signal=INIT, security_id="CUSIP.018802108 ")
    print("PASS пробел в CUSIP нулевого активного лота отклоняется без потери дневных данных")


def prove_late_book(work, module, full_dir, full_out):
    daily, states, holdings, rights = read_output(full_out)
    def unknown(data):
        mutate(data/"expected_cost.csv", lambda rows: update(rows, {"model": "H", "execution": END,
               "security_id": PG}, model="UNKNOWN"))
    _, out = scenario(work, "unknown-book-commission", full_dir, module/"run.py", unknown, success=False)
    rd, rs, rh, rr = read_output(out)
    same(({k: v for k, v in rd.items() if k[1] <= SIGNAL}, rs, rh, rr),
         ({k: v for k, v in daily.items() if k[1] <= SIGNAL}, states, holdings, rights), "unassigned late row")
    diagnostic(out, "UNKNOWN", model="UNKNOWN", execution=END)
    print("PASS поздняя комиссия с неизвестной книгой сохраняет весь предыдущий префикс")


def prove_check_rejects_bad_evidence(work, module, full_dir, prefix_dir):
    def outside(data):
        mutate(data/"closes.csv", lambda rows: [*rows, dict(rows[-1], date="2020-02-04")])
    bad, out = scenario(work, "unaccepted-full-matrices", full_dir, module/"run.py", outside, success=False)
    diagnostic(out, "STOP", date="2020-02-04")
    insist(len(read_output(out)[0]) == 69, "all independent values really remain")
    rejection = cmd(module/"check.py", bad, out)
    negative(rejection, "checker reuses STOP")
    insist("STOP" in rejection.stderr + rejection.stdout, rejection.stderr + rejection.stdout)
    print("PASS проверяющий не принимает полные дневные таблицы с STOP расчета")

    def wrong_plan(data):
        mutate(data/"planned_dates.csv", lambda rows: update(rows, {"origin": "2020-01-09", "security_id": VZ},
               scheduled_date="2020-02-04"))
    wrong, won = scenario(work, "bad-proof-plan", prefix_dir, module/"run.py", wrong_plan)
    rejected_plan = work/"false-plan.csv"
    rejection = cmd(module/"check.py", wrong, won, "--proof", rejected_plan)
    negative(rejection, "untrusted planned date")
    insist(VZ in rejection.stderr + rejection.stdout and not rejected_plan.exists(),
           rejection.stderr + rejection.stdout)
    print("PASS проверяющий отклоняет подмену известной плановой даты без платежного исхода")


def prove_postings(work, module, full_dir, full_out):
    daily, states, holdings, rights = read_output(full_out)
    current_pay = F("78.72")
    additional = daily["H", END][0] - current_pay + F(1, 1000000)
    full_events = get(full_dir/"all_events.csv")
    same(F(selected(full_events, model="H", date=END, security_id=VZ, type=PAY)["amount_usd"]), current_pay,
         "exact pay witness")
    trade = next(r for r in get(full_dir/"archive_fills.csv") if r["model"] == "H" and r["execution"] == END and
                 int(r["archived_fill"]) > 0)
    key = {k: trade[k] for k in TRADE}
    def raise_fee(folder):
        cost = folder/"expected_cost.csv"
        fee = F(selected(get(cost), **key)["commission_usd"])
        mutate(cost, lambda rows: update(rows, key, commission_usd=str(fee + additional)))
    def sunday(folder):
        raise_fee(folder)
        mutate(folder/"all_events.csv", lambda rows: update(rows, {"model": "H", "date": END,
               "security_id": VZ, "type": PAY}, date="2020-02-02"))
    _, after = scenario(work, "after-trade", full_dir, module/"run.py", raise_fee, success=False)
    diagnostic(after, "STOP", model="H", execution=END)
    _, before = scenario(work, "non-session", full_dir, module/"run.py", sunday)
    bd, bs, bh, br = read_output(before)
    expected = dict(daily)
    cash, postponed, claims, equity, nav = expected["H", END]
    expected["H", END] = (cash - additional, postponed, claims, equity, nav - additional)
    same((bd, bs, bh, br), (expected, states, holdings, rights), "non-session versus same session")
    insist(all(day != "2020-02-02" for _, day in bd), "non-session valuation")
    print("PASS выплата воскресенья доступна до сделки, выплата понедельника после сделки")

    def extra_pay(folder):
        def duplicated(rows):
            p = selected(rows, model="B", date=END, security_id=VZ, type=PAY)
            return [*rows, dict(p, date="2020-02-02")]
        mutate(folder/"all_events.csv", duplicated)
    _, repeated_zero = scenario(work, "repeat-zero", full_dir, module/"run.py", extra_pay, success=False)
    diagnostic(repeated_zero, "STOP", model="B", security_id=VZ, origin="2020-01-09")
    print("PASS явный ноль подчиняется однократности выплаты")


def main():
    repo = Path(sys.argv[1]).resolve()
    module = repo/MODULE
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        full_dir, full_out, prefix_dir, prefix_out = [work/x for x in ("full-in", "full-out", "prefix-in", "prefix-out")]
        for scope, source, dest in (("full", full_dir, full_out), ("prefix", prefix_dir, prefix_out)):
            ready(cmd(module/"prepare.py", scope, source), scope)
            ready(cmd(module/"run.py", source, dest), scope)
            ready(cmd(module/"check.py", source, dest, "--proof", dest/"planned_open_rights.csv"), scope)
        ready(cmd(Path(__file__).parent/"independent.py", repo, full_out, prefix_out), "independent comparator")
        prove_past(work, module, full_dir, prefix_dir, full_out, prefix_out)
        prove_disjoint(work, module, full_dir, full_out)
        prove_postings(work, module, full_dir, full_out)
        prove_late_bad_keys(work, module, full_dir, full_out)
        prove_late_book(work, module, full_dir, full_out)
        prove_check_rejects_bad_evidence(work, module, full_dir, prefix_dir)


if __name__ == "__main__":
    main()
