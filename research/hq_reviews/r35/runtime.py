"""Локальная сверка численной среды R25 без вызова поиска"""
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]))

from research.hq_reviews.r25 import pilot


def check():
    if any(os.environ.get(k)!="1" for k in pilot.THREADS):
        raise ValueError("set all five R25 thread variables to 1 before startup")
    actual = pilot.environment()
    expected = json.loads((pilot.HERE/"environment.json").read_bytes())
    if actual!=expected:
        raise ValueError([name for name in expected if actual.get(name)!=expected[name]])
    print(json.dumps(dict(detected=actual,thread_settings={k:os.environ[k] for k in pilot.THREADS},
                     match=True,authorization="NOT_GRANTED",searches=0),sort_keys=True,indent=2))


if __name__=="__main__":
    check()
