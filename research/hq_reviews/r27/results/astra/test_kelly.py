"""Адресные подмены на отдельных копиях. Поиск не запускается"""
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import kelly
from sources import Sources, NOMINAL, R25, Refusal, digest, records, require, select


def tests(root):
    source = Sources(root)
    api = source.module
    h = source.packet("H","2020-01-31")
    b = source.packet("B",h.signal)
    empty = source.packet("B","2020-11-30")
    cases = []
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        def expect(name, fn, reason, status="STOP"):
            dest = base/name
            try:
                fn(dest)
            except Refusal as exc:
                matched = exc.status == status and reason in exc.reason and not dest.exists()
                cases.append([name,status,exc.status,reason,"PASS" if matched else "FAIL"])
            else:
                cases.append([name,status,"ACCEPTED",reason,"FAIL"])

        def reject(name, packet, reason):
            expect(name,lambda d:kelly.prepare(root,packet,d),reason)

        def changed(p, files, reissue=False):
            lock = p.lock
            if reissue:
                body = json.loads(lock)
                body["hashes"].update({k:digest(v) for k,v in files.items()})
                lock = api.encode(body)
            return replace(p,lock=lock,files={**p.files,**files})

        reject("wrong_day",replace(h,signal="2019-12-31"),"manifest")
        reject("foreign_book",replace(h,model="B"),"manifest")
        reject("foreign_forecast",changed(h,{"forecast.json":b.files["forecast.json"]}),"forecast.json")
        swapped = json.loads(h.files["forecast.json"])
        swapped["ids"].reverse()
        reject("reissued_forecast",changed(h,{"forecast.json":api.encode(swapped)},True),"manifest")
        reject("swapped_matrix",replace(h,matrices={**h.matrices,"once":h.matrices["separate"]}),"once")
        reject("foreign_file",changed(h,{"fills.csv":b""}),"file set")
        holdings = records(h.files["holdings.csv"])
        fe = next(r for r in holdings if r["security_id"] == "CUSIP.337932107")
        require(fe["held_shares"] == "148","H","test","own FE")
        fe["held_shares"] = "149"
        archive = api.table(holdings,api.HELD)
        ref = select(source.csv(R25/"results/astra/balances.csv"),"H",h.signal)
        require(digest(archive) == ref["archive_holdings_sha256"],"FE","test","archive mismatch")
        reject("archived_FE",changed(h,{"holdings.csv":archive}),"holdings.csv")
        reject("reissued_FE",changed(h,{"holdings.csv":archive},True),"manifest")
        # Два согласованных изменения оставляют тождество NAV верным
        state = records(empty.files["state.csv"])
        state[0].update(settled_usd="99999",rights_usd="1")
        fake = changed(empty,{"state.csv":api.table(state,api.STATE)},True)
        reject("balanced_fake_snapshot",fake,"manifest")
        expect("verify_fake_snapshot",lambda d:kelly.verify(root,fake,None,d),"manifest")
        reject("missing_manifest",replace(empty,lock=b""),"manifest")
        expect("no_proof",lambda d:kelly.verify(root,empty,None,d),"no evidence","UNKNOWN")

        # После подготовки меняем одновременно файл и локальную опись. Аргументы поиска не выдаются
        work = base/"job"
        plan = kelly.prepare(root,empty,work)
        require(plan["searches"] == 0 and not (work/"evidence").exists(),"B","test","unexpected search")
        (work/"input/state.csv").write_bytes(fake.files["state.csv"])
        path = work/"code/inputs.json"
        info = json.loads(path.read_bytes())
        key = f"B_{empty.signal}/state.csv"
        info["kit_sha256"][key] = digest(fake.files["state.csv"])
        path.write_bytes(api.encode(info))
        expect("staged_manifest",lambda d:kelly._check(work,("B",empty.signal),"inspect"),"dated manifest SHA-256")

        old = NOMINAL/"decisions"/("H_"+h.signal)
        evidence = base/"evidence"
        evidence.mkdir()
        for name in kelly.EVIDENCE:
            (evidence/name).write_bytes(source.read(old/name))
        proof = evidence/"proof.json"
        original = proof.read_bytes()
        proof.unlink()
        expect("missing_proof",lambda d:kelly.verify(root,h,evidence,d),"proof.json missing","UNKNOWN")
        altered = json.loads(original)
        # Не меняем ни хеши задачи, ни грань, ни назначенные количества
        altered[0]["gross_min"] = "0"
        proof.write_bytes(api.encode(altered))
        expect("corrupt_certificate",lambda d:kelly.verify(root,h,evidence,d),"certificate mismatch")
        proof.write_bytes(original)
        # Положительная проверка охватывает повторное чтение точных границ и запаса HOLD
        confirmed = base/"good"
        answer = kelly.verify(root,h,evidence,confirmed)
        actual = (confirmed/"targets.csv").read_bytes()
        expected = source.read(old/"targets.csv")
        equal = actual == expected and answer["certificates"] == 4 and len(records(actual)) == 20
        cases.append(["roundtrip_CELL_HOLD","PASS","PASS" if equal else "STOP",
                      "verified rational bounds and HOLD margins","PASS" if equal else "FAIL"])
        targets = evidence/"targets.csv"
        rows = records(targets.read_bytes())
        row = next(r for r in rows if r["security_id"] == "CUSIP.337932107")
        require(row["target_shares"] == "202","FE","test","target baseline")
        row["target_shares"] = "201"
        targets.write_bytes(api.table(rows,kelly.TARGET))
        expect("corrupt_target",lambda d:kelly.verify(root,h,evidence,d),"target mismatch")
    return cases


if __name__ == "__main__":
    result = tests(Path(sys.argv[1]))
    for row in result:
        print(*row)
    sys.exit(0 if all(row[-1] == "PASS" for row in result) else 2)
