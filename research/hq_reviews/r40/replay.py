"""Воспроизвести пять ролей на описях, полученных до опыта штаба"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(ROOT))

from research.hq_reviews.r27.replay import files

ASSIGNMENT = "33f06841a1f58e664e2125ec1ac8683687558125"
BASE = "4df11d767515178360aa14cf75fd298d0e05a082"
R39 = Path("research/hq_reviews/r39")


def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT)


def materialize(root):
    paths = [line.removeprefix("/") for line in (HERE/"sparse.txt").read_text().splitlines()]
    names = git("ls-files","-z","--",*paths).decode().split("\0")
    for name in filter(None,names):
        source = ROOT/name
        if not source.is_file() or source.is_symlink():
            raise ValueError(name)
        (root/name).parent.mkdir(exist_ok=True,parents=True)
        shutil.copyfile(source,root/name)
    # Эти файлы изменились в штабе после выдачи задания. Возвращаем их только в копии
    for name in (Path("ROADMAP.md"),R39/"inputs/handoff.sha256",R39/"inputs/short_lock.csv",
                 R39/"short.py",R39/"test_short.py"):
        (root/name).write_bytes(git("show",f"{ASSIGNMENT}:{name}"))


def replay(destination):
    spec = json.loads((HERE/"inputs.json").read_bytes())
    if spec["assignment"]!=ASSIGNMENT or spec["decision"]!=BASE:
        raise ValueError("revision")
    if set(spec["roles"])!={"astra","sol_1","sol_2","terra_a","terra_b"}:
        raise ValueError("roles")
    destination.mkdir()
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        materialize(root)
        total = 0
        for role,info in spec["roles"].items():
            path = R39/"results"/role
            if str(path)!=info["path"] or git("rev-parse","HEAD:"+str(path)).decode().strip()!=info["tree"]:
                raise ValueError((role,"tree"))
            out = destination/role
            with (destination/(role+".log")).open("xb") as log:
                subprocess.run([sys.executable,"-I","-B",root/path/"run.py",root,out],
                               stdout=log,stderr=subprocess.STDOUT,cwd=root,check=True)
            expected,actual = files(ROOT/path/"output"),files(out)
            if not expected or actual!=expected:
                raise ValueError((role,sorted(str(f) for f in expected.keys()|actual.keys()
                                             if expected.get(f)!=actual.get(f))))
            print(role,"MATCH",len(actual),flush=True)
            total += len(actual)
        print("MATCH",total,"files")
        subprocess.run([sys.executable,"-I","-B",root/HERE.relative_to(ROOT)/"joint.py",
                        destination/"join"],cwd=root,check=True)


if __name__=="__main__":
    replay(Path(sys.argv[1]).resolve())
