"""Общий повтор R60 по правилам R27, без повторного чтения реестров"""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from research.hq_reviews.r27 import replay


if __name__ == "__main__":
    replay.HERE = HERE
    replay.replay(Path(sys.argv[1]).resolve())
