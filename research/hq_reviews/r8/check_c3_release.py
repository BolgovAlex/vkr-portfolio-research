"""Check the published C3 summaries and optional pinned copies before a new stage.

No market APIs, archive imports, scoring, authorization or portfolio simulation.
Use the verifier from a separate reviewed commit. Preserve all original bytes.
"""
import argparse
import hashlib
import json
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory

LAUNCH = "3dccc0e80b4bf016c3c5bc487a6864156e1df8bc"
REPORT = "7a6e1c5ded2d37e1f98d1b4fd7dcd1352c9cca23"
PROOF = "0f8f227b65d86350ac869fbeff6fca57c9cf83067a0487fde81f8ff648a250c2"
JOURNAL = "e030937c0917296990d9518c9caddd21e4fcd914f0cc5064d508e72111397ec8"
ORIGINAL = {"attempt.json", "result.json"}
REPLAY = {"candidates.jsonl", "first-decision.json", "common-book.json",
          "second-decision.json", "second-admission.json", "second-inputs.json",
          "second-window.npy"}
EVIDENCE = {
    "code-identity.json": "6b1321bdd839c3c402b5ffea9432074a9e0314de509e1c35a5ae4a067f961805",
    "freeze-sha256.json": "1d048d9138fa8ab76fa5439994770ac4a3b273a38d5b40b46e591eeab81bc992",
    "h2-review.json": "a21e3ca4d1e9fe830c67bb5b80290fbf389c8f1971eb76c7b615dffebe6f5595",
    "h2-sha256.json": "f1dfc37670bee25817909da662a69fbf5762f0a48d85cd57bddd27dadb050aa7",
    "h2.json": "48dd9c608cdea263d43284ef379df52f64a1470c805e493213bbe4736078f971",
    "hq-nominal.json": "3ab215d32cd3b4bf814226b738a6b5a3850fd95c49d24c96106e129179dd47cd",
    "hq-self-test.json": "72c28a57828c72aeb3e11668eac67c0688849f729387e92cf1d1d41132165a9c",
    "independent-ledger-risk.json": "a5139458167d0c3809bb5059ed6439c9465e75a19b8749edc07aab34f6af3775",
    "independent-math.json": "e6940a62fab34fcf84a5f5b69a69b78edfff10f6377e68660313a423070d47c3",
    "launch.json": "101e491f0c89d7a9468c75ca172690b08864ea27f27699be1e688ecf3d2f36f0",
    "ledger-cross.json": "54dfcd6f512d10f3f034fce9be3ac6fa4cdd9a60674da77c239b0bfe0d665fd6",
    "p23.log": "c28aa7feb908df7c0cb7cfb05136a661dcd1195e1b404a8b217926025622fb1a",
    "reserve-masks.json": "5377ceaf0807793e01699f8271d0f00716ee7516264695fda053aa7862cbab72",
    "selection.json": "137fd24546bbedd19f2fd58ea36a5de2767227cbe79842d587ad41db551e1943",
    "winner-gate.json": "e89d717f1b0942aba82e696c036947aea754e021e6462aab4f7fa5c23e305406"
}


def require(test, label):
    if not test:
        raise ValueError(label)


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for buf in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(buf)
    return h.hexdigest()


def verified(path, expected):
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == expected, path.name)
    return data


def pinned_dir(path, pins, names):
    for name in sorted(names):
        f = path / name
        require(f.stat().st_size == pins["bytes_by_file"][name] and
                sha(f) == pins["files_sha256"][name], name)


def public(evidence, core):
    raw = {name: verified(evidence/name, h) for name, h in EVIDENCE.items()}
    def load(stem):
        return json.loads(raw[stem + ".json"], parse_float=D)
    launch, code, frozen = map(load, ("launch", "code-identity", "freeze-sha256"))
    hp, h, hr = map(load, ("h2-sha256", "h2", "h2-review"))
    s, proof, oracle = map(load, ("selection", "independent-ledger-risk", "independent-math"))
    ledger, gate, nom = map(load, ("ledger-cross", "winner-gate", "hq-nominal"))
    require(launch["launch_commit"] == frozen["launch_commit"] == hp["launch_commit"]
            == code["commit"] == oracle["run"] == LAUNCH, "launch")
    require(launch["launch_manifest_sha256"] == frozen["launch_manifest_sha256"], "manifest")
    require(EVIDENCE["freeze-sha256.json"] == launch["frozen_external_pin_sha256"]
            == hp["frozen_external_pin_sha256"] == proof["freeze_pin_sha256"]
            == oracle["frozen_pin_sha256"], "pin")
    require(PROOF == launch["independent_receipt_sha256"] == hp["independent_receipt_sha256"]
            == h["proof_sha256"], "external review")
    require(set(frozen["files_sha256"]) == set(frozen["bytes_by_file"]) == ORIGINAL | REPLAY,
            "original set")
    require(len(code["sha256"]) == 22 and len(code["imports"]) == 18, "file set")
    if core is not None:
        for name, expected in code["sha256"].items():
            require(sha(core/name) == expected, name)
    require(launch["launch_exit"] == 0 and s["status"] == "awaiting_independent_review"
            and s["requested"] == s["received"] == ["2021-06-30","2021-07-30"]
            and s["source"] == "p19-mode1-base" and oracle["no_keeper"], "scope")
    n = s["selection"]
    require(frozen["files_sha256"]["candidates.jsonl"] == n["canonical_sha256"]
            == h["canonical_sha256"] == oracle["canonical_sha256"] == nom["canonical_sha256"]
            == JOURNAL, "journal")
    require(n["group_leaves"][0]*n["group_leaves"][1] == n["pair_trials"]
            == n["nominal_rejected"] + n["enumerated_vectors"] == 1741480, "pairs")
    require(sum(n["group_trials"]) == s["P"] == 18827 and
            2 + sum(n["group_shifts"]) + s["P"] + n["pair_trials"]
            == n["work"] == nom["work"] == 1760370, "work")
    require(sum(nom["split"]) == n["enumerated_vectors"] == n["canonical_rows"]
            == n["matched_controls"] + n["variance_rejected"] + n["variance_eligible"]
            == 788352 and n["cash_rejected"] == 0, "counts")
    require(gate["variance_pass_rows_reviewed"] == n["variance_eligible"] == 472804
            and 2*(s["native_names"]+1)*n["variance_eligible"] == oracle["explicit_masks"],
            "masks")
    require(n["positive_candidates"] == {"F":409,"J":638} and hr["positive_h"] == 345,
            "positive")
    require(s["session_closes"] == ledger["valuations"] == 22 and s["fills"] == 40, "book")
    book = {k:D(v) for k,v in s["book"].items()}
    require(sum(book[k] for k in book if k != "nav_usd") == book["nav_usd"]
            == D(ledger["nav_usd"]) == D("99883.429057"), "NAV")
    require(D(s["gross_usd"])*D("0.0003") == D(s["fees_usd"])
            and D("100000")-D(s["gross_usd"])-D(s["fees_usd"]) == book["settled_cash_usd"],
            "cash")
    pk = proof["risk"]["packages"]
    require(len(pk) == len({p["order_sha256"] for p in pk}) == s["unique_admitted"] == 4
            and sorted(p["roles"][0] for p in pk) == ["F","J","M","S"]
            and all(p["sales"] == 0 and p["passed"] and p["states_compared"] == 4 for p in pk),
            "local risks")
    require([(s["contrasts"]["J-"+x]["buys"]["changed"],
              s["contrasts"]["J-"+x]["buys"]["l1_lots"]) for x in "FMS"]
            == [(8,9),(16,16),(12,12)], "orders")
    j, m = (s["packages"][k] for k in "JM")
    require((j["total_cents"], j["reserve_usd"]) == (m["total_cents"], m["reserve_usd"])
            == (74742, "784.915404"), "matched pair")
    require(h["H_same_as_roles"] == ["F"] and h["pair_controls_and_lots"]["F-H"]["same_m"]
            and not h["pair_controls_and_lots"]["H-J"]["same_m"]
            and h["parity"]["status"] == "matched", "H2")
    scores = {r: v["score_and_mask_by_rule"] for r,v in h["roles"].items()}
    for k in "FHJ":
        require(scores["F"][k] == scores["H"][k], "fixed F=H")
    for pair, row in h["pairs"].items():
        a,b = pair.split("-")
        gain = scores[b][b]["score"]-scores[a][a]["score"]
        require(abs(gain-row["change_usd"]) < D("1e-14"), pair)
    gains = h["pairs"]
    require(abs(gains["F-H"]["change_usd"]+gains["H-J"]["change_usd"]
                -gains["F-J"]["change_usd"]) < D("1e-14"), "telescoping")
    require(all(scores[k]["H"]["mask_index"] == scores[k]["J"]["mask_index"]
                for k in ("F","J")), "displayed active masks")
    left = scores["F"]["H"]["score"] - scores["J"]["H"]["score"]
    right = scores["J"]["J"]["score"] - scores["F"]["J"]["score"]
    require(left > 0 and right > 0, "crossing")
    # Arithmetic on printed summaries only. No full-list or exact mask claim.
    output = dict(launch=LAUNCH, report=REPORT, evidence_files=len(raw),
                  core_files_checked=22 if core else 0, nominal=n["canonical_rows"],
                  work=n["work"], eligible=n["variance_eligible"], nav=s["book"]["nav_usd"],
                  F_over_J_under_H=str(left), J_over_F_under_J=str(right),
                  two_package_score_crossing_estimate=str(left/(left+right)),
                  two_package_band_edge_estimate=str((left-D("1e-9"))/(left+right)),
                  exact_choice=n["exact_selection_status"])
    return frozen, hp, output


def local_check(frozen, hp, attempt, replay=None, h2=None):
    require(attempt is not None, "original required")
    root = attempt/"frozen"
    require(sha(attempt/"frozen-external-pin.json") == EVIDENCE["freeze-sha256.json"], "pin")
    require(sha(attempt/"independent.json") == PROOF, "receipt")
    pinned_dir(root, frozen, ORIGINAL | REPLAY)
    if replay is not None:
        require(replay.resolve() != root.resolve(), "use a fresh replay")
        for name in REPLAY:
            require(not (replay/name).samefile(root/name), "original reused as replay")
        pinned_dir(replay, frozen, REPLAY)
    if h2 is not None:
        pinned_dir(h2, hp, {"h2-masks.jsonl.gz","result.json"})


def self_test():
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        names = ORIGINAL | REPLAY
        for n in names:
            (path/n).write_bytes(n.encode())
        pins = {"files_sha256":{n:sha(path/n) for n in names},
                "bytes_by_file":{n:(path/n).stat().st_size for n in names}}
        pinned_dir(path, pins, names)
        for n in sorted(names):
            old = (path/n).read_bytes()
            (path/n).write_bytes(b"!"+old[1:])
            try:
                pinned_dir(path, pins, names)
            except ValueError as exc:
                require(str(exc) == n, "wrong error")
            else:
                raise RuntimeError("mutation accepted")
            (path/n).write_bytes(old)
        pinned_dir(path, pins, names)
    print("9 single-byte corruptions rejected")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--self-test", action="store_true")
    for arg in ("evidence","core","attempt","replay","h2"):
        p.add_argument("--"+arg, type=Path)
    args = p.parse_args()
    if args.self_test:
        self_test()
    if args.evidence:
        frozen, hp, output = public(args.evidence, args.core)
        if args.attempt or args.replay or args.h2:
            local_check(frozen, hp, args.attempt, args.replay, args.h2)
        print(json.dumps({**output, "original_checked":bool(args.attempt),
                          "replay_checked":bool(args.replay), "h2_checked":bool(args.h2)},
                         sort_keys=True))
    elif not args.self_test or args.core or args.attempt or args.replay or args.h2:
        p.error("--evidence DIR is required for verification")
