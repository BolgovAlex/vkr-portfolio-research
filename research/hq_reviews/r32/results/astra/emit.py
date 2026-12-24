"""Сериализация из уже проверенного рабочего каталога, только в канал родителя"""
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "r31/results/astra"))
    import derive

    _, raw = derive.markowitz(sys.argv[2]) if sys.argv[1] == "M" else derive.kelly()
    sys.stdout.buffer.write(raw)
