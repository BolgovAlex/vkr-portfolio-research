"""Reconcile both official B8 receipts with the independent full-list scan."""
import json
import sys
from fractions import Fraction as Q
from hashlib import file_digest
from pathlib import Path

import stream
from witness import PINS, exact_masks

def require(test, label):
    if not test:
        raise ValueError(label)

def sha(path):
    with path.open("rb") as file:
        return file_digest(file,"sha256").hexdigest()

def verify(root,run):
    broad=json.loads((root/"boundary.json").read_bytes())
    all_masks=json.loads((root/"witness.json").read_bytes())
    conversion=run/"conversion"
    receipts=run/"b8-run"
    source=conversion/"rows.jsonl"
    compare=root/"repeat"
    require(sha(source)==sha(compare/"rows.independent.jsonl")==broad["rows_sha256"],"full converted rows")
    output={"checker":"B8-C3 independent review","code_commit":"0bd005628e32171d14ffab216e0327bb32644363",
            "b8_commit":"414e35df2c6b7f7cd6e12e669e6555794dbd9d4e",
            "independent_expected_evidence_sha256":sha(compare/"trusted-hashes.json"),
            "independent_boundary_evidence_sha256":sha(root/"boundary.json"),
            "independent_witness_evidence_sha256":sha(root/"witness.json"),
            "failed_inputs_log_sha256":sha(root/"refusals/run.log"),
            "rows_sha256":sha(source),"rows_bytes":source.stat().st_size,"checks":{}}
    for mode,digest in PINS.items():
        mf=conversion/(mode+".json")
        receipt=receipts/(mode+".json")
        retained=receipts/(mode+".retained")
        require(sha(mf)==sha(compare/(mode+".independent.json"))==digest,"full contract independently expected")
        c=json.loads(mf.read_bytes())
        out=json.loads(receipt.read_bytes())
        independent=broad["checks"][mode]
        pinpoint=all_masks[mode]
        require(out["status"]=="VERIFIED" and out["winner"]==independent["endpoint_winner"]
                and out["fallback"] is False
                and out["left"]==independent["left"] and out["closed"] is independent["closed"]
                and out["endpoint_max_usd"]==independent["full_endpoint_score_usd"]
                and out["guard_usd"]==pinpoint["guard_usd"],"exact interval and guard")
        require(out["a"]=="17/25" and Q(out["guard_usd"])>0,"narrowed program preconditions")
        point=Q(out["witness"])
        require(Q(out["a"])<=point<Q(out["left"]),"official witness is to the left")
        numbered=[]
        for line in retained.read_bytes().splitlines(keepends=True):
            raw_rank, raw_line=line.split(b"\t",1)
            numbered.append((int(raw_rank),raw_line))
        require([rank for rank,_ in numbered]==[c["F_rank"],c["J_rank"]] and len(numbered)==out["retained"],"retained ranks")
        expected={c["count"]-1-rank:data for rank,data in numbered}
        with source.open("rb") as file:
            for i,raw in enumerate(file):
                if i in expected:
                    require(expected.pop(i)==raw,"retained row bytes with original rank")
        require(not expected,"retained ranks outside full list")
        require(sha(retained)==out["kept_sha256"] and retained.stat().st_size==out["kept_bytes"],"retained size and hash")
        scores=[exact_masks(*json.loads(raw),c["H"],c["J"],point,c["unit"]) for _,raw in numbered]
        e=Q(c["e"],c["unit"])
        require(scores[0][0]-scores[1][0]>e and scores[0][0]>e,"witness picked F outside J band")
        require(scores[0][1]==[7] and scores[1][1]==[21],"official witness 28 masks")
        require(stream.verify_receipt(mf,source,digest,retained,out),"pinned verify_receipt independent repeat")
        output["checks"][mode]={"left":out["left"],"closed":out["closed"],
                                "rank_at_left":c["J_rank"],"rank_at_official_witness":c["F_rank"],
                                "official_witness":out["witness"],"official_witness_masks":[7,21],
                                "official_witness_F_minus_J_usd":str(scores[0][0]-scores[1][0]),
                                "guard_usd":out["guard_usd"],"manifest_sha256":digest,
                                "b8_receipt_sha256":sha(receipt),"retained_sha256":sha(retained),
                                "retained":out["retained"],"source_count":out["source_count"],
                                "verify_receipt":True}
    return output

if __name__=="__main__":
    print(json.dumps(verify(Path(sys.argv[1]),Path(sys.argv[2])),indent=2,sort_keys=True))
