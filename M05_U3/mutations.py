"""From the repository root, run python -B M05_U3/mutations.py. No inputs are written."""
import copy
import runpy

if not __debug__:
    raise RuntimeError("Run without -O")

review = runpy.run_path("M05_U3/reviewer.py")
data = review["validate_inputs"]()
records = review["archive"](data)
fixed = review["verify_rights"](data, records)
tables = review["load_tables"]()
cuts = review["thresholds"]()
key = review["B"], "separated", review["DSTAR"]
rows = tables[key]
F = review["F"]


def test(name, modified):
    try:
        review["verify_group"](key, modified, records, fixed, cuts)
    except AssertionError:
        print(name, "rejected")
    else:
        raise AssertionError(name + " accepted")


review["verify_group"](key, rows, records, fixed, cuts)
for field, value in [("brackets", "[)"), ("zero_t", F(0)), ("delta_low", review["EPS"]),
                     ("loose_high", F(0)), ("sign", "+"), ("K_high", F(0)), ("high", F(0))]:
    candidate = copy.deepcopy(rows)
    candidate[0][0][field] = value
    test(field, candidate)
candidate = copy.deepcopy(rows)
node = candidate[-1][1][1]
candidate[-1][1][1] = node[:2] + (node[2] + F(1, 10**18),) + node[3:]
test("small change at middle node", candidate)
test("duplicate range", rows + [rows[0]])
test("missing range", rows[1:])
print("PASS 10 rejected mutations")
