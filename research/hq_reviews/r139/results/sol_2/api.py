"""Доступность подготовленного пакета в заданном режиме"""

from r139 import feed


def access(s, mode):
    delta = feed.decide(s, mode)
    if mode == "complete":
        eligible = s["group"] == "complete"
    elif mode == "skip":
        eligible = not s["held"]
    else:
        eligible = True
    return dict(eligible=eligible, admitted=delta is not None, active=delta is not None and any(delta))
