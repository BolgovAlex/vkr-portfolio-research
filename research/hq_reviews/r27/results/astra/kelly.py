"""Вход одной задачи Келли. Функции подготовки и верификации не вызывают поиск"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
if __package__:
    from .sources import Sources, Refusal, R22, MODES, digest, require, records
else:
    sys.path.insert(0,str(HERE))
    from sources import Sources, Refusal, R22, MODES, digest, require, records

EVIDENCE = ("source.json","candidate.json","proof.json","status.json","targets.csv")
COMMAND = ("python3.13","-I","-S","-B","code/run.py","input","evidence")
TARGET = "model signal security_id rule_status target_shares".split()

# Адаптер загружается до scenarios и действует только в отдельном процессе задачи
CALENDAR = '''from r22_common import *
raw = (HERE/"inputs.json").read_bytes()
if digest(raw) != "{fingerprint}":
    raise SystemExit("dated manifest SHA-256")
binding = json.loads(raw)
model, signal = binding["key"]
DAYS = tuple(dict.fromkeys((binding["initial"], signal)))
NEXT = {{signal: binding["execution"]}}
GROUPS = ((model,signal),)
'''


def _stage(sources, bound, work, verification):
    code, folder = work/"code", work/"input"
    code.mkdir()
    folder.mkdir()
    for name, raw in bound.files.items():
        (folder/name).write_bytes(raw)
    label = bound.model+"_"+bound.signal
    lock = json.loads(bound.lock)
    binding = dict(key=[bound.model,bound.signal],initial=sources.initial,execution=lock["execution"],
                   ids=lock["ids"],matrices={m:lock["matrices"][m]["matrix_sha256"] for m in MODES},
                   kit_sha256={label+"/"+k:v for k,v in lock["hashes"].items()})
    raw = sources.module.encode(binding)
    (code/"inputs.json").write_bytes(raw)
    (code/"common.py").write_text(CALENDAR.format(fingerprint=digest(raw)),encoding="utf-8")
    (code/"r22_common.py").write_bytes(sources.read(R22/"common.py"))
    extra = ("verify.py",) if verification else ("run.py","search.py")
    for name in ("proof.py","scenarios.py",*extra):
        (code/name).write_bytes(sources.read(R22/name))
    (code/"boundary.py").write_bytes((HERE/"boundary.py").read_bytes())


def _check(work, key, action):
    proc = subprocess.run([sys.executable,"-I","-S","-B","code/boundary.py",action],
                          cwd=work,capture_output=True,text=True)
    failure = "dated manifest SHA-256" if proc.stderr.strip() == "dated manifest SHA-256" else "isolated process failed"
    require(proc.returncode == 0,key,action,proc.stdout.strip() or failure,
            "UNKNOWN" if proc.returncode == 3 else "STOP")
    result = json.loads(proc.stdout)
    require(result["key"] == list(key) and len(result["modes"]) == 4,key,action,"wrong problem")
    return result


def _accept(root, packet):
    key = packet.model, packet.signal
    try:
        sources = Sources(root)
        # Пользуемся сверенной копией, а не изменяемым словарем вызывающей стороны
        return sources, sources.authenticate(packet)
    except Refusal:
        raise
    except (ValueError,KeyError,TypeError,IndexError,OSError,ArithmeticError) as exc:
        missing = isinstance(exc,(KeyError,FileNotFoundError))
        raise Refusal(key,"source",str(exc),getattr(exc,"status","UNKNOWN" if missing else "STOP")) from exc


def prepare(root, packet, work):
    """Создать новую папку с одним входом. Вернуть команду для отдельного допуска штаба"""
    sources, bound = _accept(root,packet)
    work = Path(work).resolve()
    key = bound.model,bound.signal
    require(not work.exists(),key,"prepare","new work directory required")
    with tempfile.TemporaryDirectory(dir=work.parent) as tmp:
        stage = Path(tmp)/"stage"
        stage.mkdir()
        _stage(sources,bound,stage,False)
        result = _check(stage,key,"inspect")
        dependencies = {str(f.relative_to(stage)):digest(f.read_bytes()) for f in sorted(stage.glob("code/*"))}
        stage.rename(work)
    return dict(result,cwd=str(work),argv=list(COMMAND),python="CPython 3.13",packages=[],
                dependencies=dependencies,searches=0)


def verify(root, packet, evidence, out):
    """Заново проверить источник и доказательство, выпустить количества только при PASS"""
    sources, bound = _accept(root,packet)
    key = bound.model,bound.signal
    require(evidence is not None,key,"verify","no evidence","UNKNOWN")
    evidence, out = Path(evidence),Path(out)
    require(evidence.is_dir(),key,"verify","no evidence","UNKNOWN")
    require(not evidence.is_symlink(),key,"verify","symlink")
    require(not out.exists(),key,"verify","new output directory required")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        _stage(sources,bound,work,True)
        (work/"evidence").mkdir()
        for name in EVIDENCE:
            file = evidence/name
            require(file.is_file(),key,"verify",name+" missing","UNKNOWN")
            require(not file.is_symlink(),key,"verify",name+" symlink")
            (work/"evidence"/name).write_bytes(file.read_bytes())
        result = _check(work,key,"verify")
        raw = (work/"confirmed.csv").read_bytes()
        rows = records(raw)
        require(result["certificates"] == 4 and len(rows) == result["positions"] and
                len({r["security_id"] for r in rows}) == len(rows) and
                all(list(r) == TARGET and (r["model"],r["signal"]) == key for r in rows),
                key,"verify","coverage")
        out.mkdir()
        (out/"targets.csv").write_bytes(raw)
        return dict(result,targets_sha256=digest(raw),searches=0)
