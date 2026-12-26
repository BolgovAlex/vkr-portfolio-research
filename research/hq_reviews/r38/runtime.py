"""Проверка родительского и дочернего интерпретаторов R25 без вызова поиска"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))

from research.hq_reviews.r37.results.sol_2 import process_call


def inspect_runtime():
    actual = process_call.observe_runtime()
    expected = json.loads((ROOT/process_call.attempt.ENVIRONMENT).read_bytes())
    if actual.snapshot!=expected:
        raise ValueError("solver environment mismatch")
    commands = json.loads((ROOT/process_call.attempt.COMMANDS).read_bytes())
    settings = commands["9"]["environment"]["threads"]
    if any(os.environ.get(k)!=v for k,v in settings.items()):
        raise ValueError("thread settings differ")
    return actual


def check():
    actual = inspect_runtime()
    # Проверяем импорт в новом процессе с такими же флагами, как у M
    command = json.loads((ROOT/process_call.attempt.COMMANDS).read_bytes())["9"]["command"]
    if command[:3]!=["python3.13","-I","-B"]:
        raise ValueError("unexpected command")
    with tempfile.TemporaryDirectory() as work:
        result = subprocess.run([*command[:3],str(Path(__file__).resolve()),"child"],cwd=work,
                                executable=actual.executable,capture_output=True,check=True)
    if json.loads(result.stdout)!=actual.snapshot:
        raise ValueError("different child environment")
    return actual


if __name__=="__main__":
    if sys.argv[1:]==["child"]:
        print(json.dumps(inspect_runtime().snapshot,sort_keys=True))
    else:
        check()
        print("MATCH R25 parent and child, CPython 3.13.2, NumPy 2.3.5, SciPy 1.17.0, single thread")
