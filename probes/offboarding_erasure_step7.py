"""Step 7 of the shared-memory test (anthropics/claude-code#38536): when someone leaves, does their
material leave the store AND its index, or does revoking access only stop future reads?

Measured on a fresh, throw-away inspeximus store (never the live one):
  - a row store with persisted vectors, so the vector index is on disk next to the records;
  - a deterministic hashing embedder (no model, no network), so the index is real and repeatable;
  - LEAVER writes N notes, each with a unique canary string; STAYER writes N notes;
  - STAYER writes one summary DERIVED FROM three of LEAVER's notes (the copy a naive delete misses).

Then forget_subject(LEAVER), no VACUUM, and three checks, each able to fail:
  1. retrieval: no LEAVER canary comes back from recall(); STAYER's notes still do;
  2. lineage: the derived summary is erased too;
  3. bytes: scan_residue over the WHOLE store directory finds no canary in any live row, in any
     unreclaimed SQLite page, or in any other file (index, sidecars, temp files).
Control: the same scan BEFORE the erasure must find every canary (else the scan proves nothing).

Usage: python probes/offboarding_erasure_step7.py
"""
import hashlib
import json
import math
import os
import shutil
import sys
import tempfile

import inspeximus
from inspeximus import scan_residue

N = 25
LEAVER, STAYER = "dev:leaver@acme.example", "dev:stayer@acme.example"


def embed(texts):
    """Deterministic 64-dim hashing embedder: token hashes into buckets, L2-normalised."""
    single = isinstance(texts, str)
    out = []
    for t in ([texts] if single else texts):
        v = [0.0] * 64
        for tok in t.lower().split():
            v[int(hashlib.sha256(tok.encode()).hexdigest(), 16) % 64] += 1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        out.append([x / n for x in v])
    return out[0] if single else out


root = tempfile.mkdtemp(prefix="step7_")
path = os.path.join(root, "team.db")
m = inspeximus.Inspeximus(path=path, embed=embed, persist_vectors=True, receipts=True)

canaries, leaver_ids, stayer_ids = [], [], []
for i in range(N):
    c = "LVCANARY%04dQ" % i
    canaries.append(c)
    leaver_ids.append(m.remember("Investigation note %d: checkout captcha reverted, marker %s, retry storm in eu-west" % (i, c),
                                 source={"doc": LEAVER}))
    stayer_ids.append(m.remember("Runbook entry %d: deploy window is Tuesday, owner on call rotates weekly" % i,
                                 source={"doc": STAYER}))
summary = m.remember("Summary of the captcha investigation: %s %s %s" % tuple(canaries[:3]),
                     source={"doc": STAYER}, derived_from=leaver_ids[:3])


before = scan_residue(root, canaries)
found_before = {f["value_index"] for f in before["findings"]}
assert len(found_before) == N, "control failed: the scan saw %d of %d canaries before erasure" % (len(found_before), N)
hits_before = [r for c in canaries[:5] for r in m.recall(c, k=5) if any(x in r.get("text", "") for x in canaries)]
assert hits_before, "control failed: recall did not return leaver notes before erasure"

res = m.forget_subject(LEAVER, request_id="offboard-001", basis="offboarding", authorized_by="team-lead")
del m
m = inspeximus.Inspeximus(path=path, embed=embed, persist_vectors=True, receipts=True)

leak = [r for c in canaries for r in m.recall(c, k=10) if any(x in r.get("text", "") for x in canaries)]
stayer_back = [r for r in m.recall("deploy window Tuesday runbook", k=N) if "Runbook entry" in r.get("text", "")]
after = scan_residue(root, canaries)
kinds = {}
for f in after["findings"]:
    kinds[f.get("kind")] = kinds.get(f.get("kind"), 0) + 1
cert = m.erasure_certificate(request_id="offboard-001")

out = {
    "inspeximus": inspeximus.__version__, "n_leaver_notes": N, "n_stayer_notes": N,
    "control_scan_canaries_found_before": len(found_before),
    "erased": res.get("erased"), "summary_erased": summary in res.get("ids", []),
    "recall_leaks_after": len(leak), "stayer_notes_recalled_after": len(stayer_back),
    "scan_after_ok": after["ok"], "scan_after_findings_by_kind": kinds,
    "scan_after_files_checked": after["checked_files"],    "certificate_erased_ids": len(cert["erased_memory_ids"]),
}
print(json.dumps(out, indent=1))
json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "offboarding_erasure_step7.result.json"), "w"), indent=1)
shutil.rmtree(root, ignore_errors=True)
