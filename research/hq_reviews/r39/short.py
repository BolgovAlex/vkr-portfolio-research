"""Опыт 28.02.2020. Только штаб, один процесс на книгу, без подачи и исполнения"""
import argparse
import csv
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(ROOT))

from research.hq_reviews.r38 import prepare_short, runtime
from research.hq_reviews.r38.joint import digest, require
from research.hq_reviews.r38.results.astra import proof
from research.hq_reviews.r38.results.sol_1.funds import diagnose
from research.hq_reviews.r38.results.sol_2 import once

REPO = "git@github.com:BolgovAlex/vkr-portfolio-research.git"
REL = HERE.relative_to(ROOT)
CLAIM = REL/"START.json"
PERMIT = REL/"DECISION.json"
VERDICT = REL/"ADMISSION.md"
ATTEMPT = "US_20200228_DECISION_ONLY_01"


def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT,text=True).strip()


def remote():
    row = git("ls-remote","--exit-code","--heads",REPO,"refs/heads/main").split()
    require(len(row)==2 and row[1]=="refs/heads/main","ambiguous main")
    return row[0]


def save(path, data):
    with path.open("x", encoding="utf-8") as file:
        json.dump(data,file,ensure_ascii=False,indent=2,sort_keys=True,allow_nan=False)
        file.write("\n")
        file.flush()
        os.fsync(file.fileno())


def inventory():
    manifest = HERE/"inputs/short_lock.csv"
    with manifest.open(newline="") as file:
        rows = list(csv.DictReader(file,strict=True))
    names = {row["path"] for row in rows}
    require(len(names)==len(rows) and {str(REL/"short.py"),str(REL/"PROTOCOL.md"),
            "research/hq_reviews/r38/inputs/short.json","research/hq_reviews/r36/inputs/attempt.json"}<=names,
            "short inventory")
    for row in rows:
        path = ROOT/row["path"]
        require(path.resolve()==path and path.is_relative_to(ROOT) and path.is_file()
                and digest(path.read_bytes())==row["sha256"],"short input changed",row["path"])
    return digest(manifest.read_bytes())


def prepare(work):
    lock = inventory()
    observed = runtime.check()
    calls = prepare_short.checked(work/"packets")
    scope,identifier,limits = once._preflight(calls,observed,work/"run")
    require(identifier==ATTEMPT and scope=="PREPARATION_ONLY"
            and limits==dict(calls=3,kelly=8,markowitz=4,retries=0),"preparation")
    for model,call in calls.items():
        ref = proof.binding(call)
        plan = proof.clean(call,ref,work/("binding_"+model))
        require(plan["searches"]==0 and plan["signal"]=="2020-02-28","verification input",model)
    return lock,observed,calls


def admission(reviewed,lock):
    """Фиксированная форма положительного заключения, публикация только после ревью"""
    return (
        "# R39. Независимое предварительное ревью\n\n"
        "Результат - PASS, открытых замечаний по допуску нет\n\n"
        f"Проверенная ревизия - {reviewed}\n\n"
        f"SHA-256 описи - {lock}\n\n"
        f"Опыт {ATTEMPT}, только решение на 28.02.2020. Проверены условия допуска, "
        "входы, ограничение вызовов, запись начала, остановка при отказе и разделение полномочий. "
        "Три вызова H, B, M, максимум восемь поисков Келли и четыре Марковица, без повторов. "
        "Запуск разрешает отдельное решение штаба. Подача, торговля и годовой расчет закрыты\n"
    ).encode()


def gate(lock):
    require((ROOT/PERMIT).is_file() and (ROOT/VERDICT).is_file(),"NOT_GRANTED")
    require(not (ROOT/CLAIM).exists() and not (ROOT/CLAIM).is_symlink(),"already claimed")
    require(not git("status","--porcelain","--untracked-files=all"),"unclean copy")
    head = git("rev-parse","HEAD")
    reviewed = git("rev-parse","HEAD^")
    require(git("show","-s","--format=%P",head)==reviewed,"unexpected parent")
    added = set(git("diff","--name-status","--no-renames",reviewed,head).splitlines())
    require(added=={"A\t"+str(p) for p in (PERMIT,VERDICT)},"release differs from reviewed revision")
    decision = json.loads((ROOT/PERMIT).read_bytes())
    require(decision==dict(attempt_id=ATTEMPT,decision="ONE_DECISION_ONLY",reviewed=reviewed,
                           review="PASS",review_sha256=digest((ROOT/VERDICT).read_bytes()),lock_sha256=lock,
                           submission="STOP",annual="NOT_GRANTED",maximum=once.attempt.MAXIMUM),
            "invalid release")
    require((ROOT/VERDICT).read_bytes()==admission(reviewed,lock),"review verdict")
    require(remote()==head,"unpublished or stale release")
    return head


def claim(head,lock):
    # Два независимых процесса должны получить разные коммиты даже в одну секунду
    nonce = secrets.token_hex(16)
    record = dict(attempt_id=ATTEMPT,decision=head,lock_sha256=lock,owner=nonce,
                  scope="DECISION_ONLY",maximum=once.attempt.MAXIMUM,submission="STOP")
    save(ROOT/CLAIM,record)
    git("add","--",str(CLAIM))
    git("commit","-q","-m","R39: занять единственную попытку решения 28.02 до запуска","--",str(CLAIM))
    start = git("rev-parse","HEAD")
    require(git("show","-s","--format=%P",start)==head and
            git("diff","--name-status","--no-renames",head,start)=="A\t"+str(CLAIM)
            and json.loads(git("show",start+":"+str(CLAIM)))==record,"claim tree")
    # Только обычный fast-forward. При отказе или разрыве соединения продолжения нет
    # Новый коммит выше проверен как прямой потомок. Сервер должен видеть ровно его родителя
    result = git("push","--porcelain","--force-with-lease=refs/heads/main:"+head,REPO,start+":refs/heads/main")
    updates = [s for s in result.splitlines() if "\t" in s and ":refs/heads/main\t" in s]
    require(len(updates)==1 and updates[0].startswith(" \t"),"not a new fast-forward")
    require(remote()==start and not git("status","--porcelain","--untracked-files=all")
            and git("rev-parse","HEAD")==start and inventory()==lock,"claim not confirmed")
    return start


def preserve(work,model,result):
    for name,raw in (("stdout",result.stdout),("stderr",result.stderr)):
        with (work/(model+"."+name)).open("xb") as file:
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())


def launch(work):
    require(not work.is_relative_to(ROOT) and not work.exists(),"new external folder required")
    require(not (ROOT/CLAIM).exists() and (ROOT/PERMIT).is_file(),"NOT_GRANTED or already claimed")
    work.mkdir()
    lock,observed,calls = prepare(work)
    head = gate(lock)
    start = claim(head,lock)
    # Журнал Sol 2 сохраняет ограничения входа годового расписания. Допуск опыта отдельный
    receipt = dict(attempt_id=ATTEMPT,scope="DECISION_ONLY",decision=head,start=start,lock_sha256=lock,
                   environment=observed.snapshot,submission="STOP",annual="NOT_GRANTED")
    save(work/"receipt.json",receipt)
    used = []

    def invoke(argv, *, cwd, executable, env, capture_output, check):
        model = "HBM"[len(used)]
        call = calls[model]
        local = json.loads((work/"run/journal.json").read_bytes())
        row = local["records"][-1]
        require(row["phase"]=="RESERVED" and row["job"]==call.job and row["command"]==list(argv)
                and call.directory==cwd and tuple(call.description["command"])==argv
                and observed.executable==executable and capture_output and not check,"unreserved invocation")
        used.append(model)
        result = subprocess.run(argv,cwd=cwd,executable=executable,env=env,capture_output=True,check=False)
        preserve(work,model,result)
        return result

    answer = once.run_once(calls,observed,work/"run",proof.derive,diagnose,invoke)
    save(work/"result.json",dict(**answer,**receipt,invocations=used))
    print(answer["status"],answer["reason"],"invoked",",".join(used),"submission STOP")
    return 0 if answer["status"]=="PASS" else 2


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--launch",type=Path)
    args = parser.parse_args()
    if args.launch is not None:
        return launch(args.launch.resolve())
    with tempfile.TemporaryDirectory() as work:
        lock,_,_ = prepare(Path(work))
    print("MATCH three workspaces, environment and verification inputs",lock,"0 searches")
    return 0


if __name__=="__main__":
    sys.exit(main())
