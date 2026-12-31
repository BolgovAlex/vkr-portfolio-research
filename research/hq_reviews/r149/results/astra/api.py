"""Два проверяемых равенства при отсутствии доступной выручки"""


def certificate(row) -> dict:
    pair = row["plans"][0]
    if pair is None:
        return dict(status="STOP", same_buys=None, saved_sales=None)
    j, k = pair["best"], pair["simple"]
    return dict(status="OK", same_buys=j["buys"] == k["buys"],
                saved_sales=j["stock"] - k["stock"] == k["sells"] - j["sells"])
