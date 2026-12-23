"""Авторские проверки передачи одного собственного счета"""

import json

from .own import DENIED, TEST, build
from .samples import toy_step
from .sources import SLOT_KEY, Refusal, digest, encode, require


CASE_FIELDS = ("case", "scope", "authorization", *SLOT_KEY, "status", "last_accepted_date", "key", "reason",
               "ledger_sha256", "bound_sha256", "packet_lock_sha256", "origin_sha256", "rows", "limited_rows",
               "before_reserve_usd", "after_reserve_usd", "submission_available")


def restamp(job, receipt):
    raw = encode(receipt)
    return dict(job, origin=raw, origin_sha256=digest(raw))


def observe(samples, name, job, expected, message=""):
    record = dict(case=name, scope=TEST, authorization=DENIED,
                  **{field: job["slot"][field] for field in SLOT_KEY},
                  last_accepted_date="", key="", reason="", ledger_sha256=job["inventory_sha256"],
                  bound_sha256="", packet_lock_sha256="", origin_sha256=job.get("origin_sha256") or "",
                  rows="", limited_rows="", before_reserve_usd="", after_reserve_usd="", submission_available="0")
    try:
        result = build(samples.inputs.root, **job)
    except Refusal as error:
        require(error.status == expected and message in str(error), ("cases", name), str(error))
        record.update(status=error.status, last_accepted_date=error.last_accepted_date,
                      key="/".join(map(str, error.key)), reason=str(error))
        return record, None
    require(expected == "PASS", ("cases", name), "ожидался отказ")
    if result.get("scope") == TEST:
        require(result.keys().isdisjoint({"orders", "packets", "holdings", "submission", "submission_sha256"})
                and result["authorization"] == DENIED, ("cases", name), "из теста доступен документ подачи")
        rows = result["rows"]
        changed = sum(row["raw"] != row["cash_limited"] for row in rows)
        require(len(rows) == len(job["account"].holdings) and changed == 1, ("cases", name), "неполный контроль кассы")
        record.update(status="PASS", last_accepted_date=job["slot"]["signal"],
                      bound_sha256=result["bound_sha256"], packet_lock_sha256=result["packet_lock_sha256"],
                      rows=str(len(rows)), limited_rows=str(changed),
                      before_reserve_usd=result["cash"]["before_reserve_usd"],
                      after_reserve_usd=result["cash"]["after_reserve_usd"])
    else:
        expected_sha = samples.archive[job["slot"]["slot"]]["submission_sha256"]
        require(digest(result["submission"]) == result["submission_sha256"] == expected_sha,
                ("cases", name), "архивная подача отличается от общей сборки R30")
        stamp = json.loads(job["decision"])
        record.update(scope="REPLAY", status="PASS", last_accepted_date=job["slot"]["signal"],
                      bound_sha256=stamp["bound_sha256"], packet_lock_sha256=stamp["packet_lock_sha256"],
                      submission_available="1")
    return record, result


def examples(samples):
    first, jan = samples.account("1"), samples.account("4")
    home = toy_step(samples, jan)
    zero = toy_step(samples, samples.other_path(jan))
    yield observe(samples, "own_on_first_signal", toy_step(samples, first), "PASS")[0]
    accepted, original = observe(samples, "own_after_january_close", home, "PASS")
    yield accepted
    accepted, adjusted = observe(samples, "own_on_other_path", zero, "PASS")
    yield accepted
    home_prior, zero_prior = home["previous"], zero["previous"]
    if home_prior is None or zero_prior is None or original is None or adjusted is None:
        raise Refusal("STOP", ("cases", "equal_accounts"), "нет двух принятых передач для сверки")
    require(home["inventory"] == zero["inventory"] and
            home_prior["snapshot_sha256"] == zero_prior["snapshot_sha256"] and
            original["cash"] == adjusted["cash"], ("cases", "equal_accounts"), "ожидались равные счета")
    yield observe(samples, "swap_equal_accounts", dict(home, previous=zero["previous"]), "STOP",
                  "предыдущий снимок из другого")[0]
    yield observe(samples, "swap_equal_account_origins", dict(home, origin=zero["origin"], origin_sha256=zero["origin_sha256"]),
                  "STOP", "другого решения")[0]
    yield observe(samples, "missing_origin", dict(home, origin=None, origin_sha256=None), "UNKNOWN", "нет SHA-256")[0]
    yield observe(samples, "origin_sha_changed", dict(home, origin=home["origin"]+b"\n"), "STOP",
                  "SHA-256 отличается")[0]
    incomplete = restamp(home, dict(json.loads(home["origin"]), end=None))
    yield observe(samples, "no_completed_end", incomplete, "UNKNOWN", "нет завершенного END")[0]

    receipt = json.loads(home["origin"])
    receipt["end"]["targets_sha256"] = "0"*64
    yield observe(samples, "end_with_foreign_targets", restamp(home, receipt), "STOP", "не подтверждает эти цели")[0]
    receipt = json.loads(home["origin"])
    receipt["begin"]["previous_sha256"] = "0"*64
    receipt["end"]["begin_sha256"] = digest(encode(receipt["begin"]))
    yield observe(samples, "foreign_previous_end", restamp(home, receipt), "STOP", "привязан к другому END")[0]
    receipt = dict(json.loads(home["origin"]), scope="OWN", authorization="GRANTED")
    yield observe(samples, "own_cannot_issue", dict(restamp(home, receipt), test_only=False),
                  "STOP", "NOT_GRANTED")[0]
    yield observe(samples, "test_confirmation_cannot_issue", dict(home, test_only=False), "STOP",
                  "происхождение другого режима")[0]
    yield observe(samples, "replay_r30_handoff", samples.replay(jan), "PASS")[0]
