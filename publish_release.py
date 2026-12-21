#!/usr/bin/env python3
"""Merge a full rescan and prepare it as a GitHub release.

Usage: python publish_release.py <artifacts_dir> <manifest_csv> <baseline_csv.gz> <out_dir>

Writes to <out_dir>:
  hashes.csv.gz        every manifest file. A file this scan could not reach keeps
                       its row from the baseline (marked carried_from_baseline=1), so
                       next month always has something to compare against.
  changes.csv          files whose hash differs from the baseline, plus 200 -> 404s.
  changed-NN.tar       the changed PDFs themselves, split under GitHub's 2 GB asset cap.
  SUMMARY.md           counts, for the release notes.

Exit 3 (and publish nothing) if more than MAX_HOLES files are missing: a scan with
failed chunks must not become anyone's baseline. Re-run the failed jobs instead.
"""
import csv, glob, gzip, os, sys, tarfile
from collections import Counter

MAX_HOLES = 1000
PART = 1_900_000_000

art, manifest, base_path, out = sys.argv[1:5]
os.makedirs(out, exist_ok=True)

rows = {}
for fp in sorted(glob.glob(os.path.join(art, "**", "results_*.csv"), recursive=True)):
    with open(fp, newline="") as f:
        for r in csv.DictReader(f):
            rows.setdefault(r["efta"], r)

with open(manifest, newline="") as f:
    want = [r["efta"] for r in csv.DictReader(f)]
base = {}
if os.path.exists(base_path):
    with gzip.open(base_path, "rt", newline="") as f:
        base = {r["efta"]: r for r in csv.DictReader(f)}

answered = lambda r: r and r.get("status") in ("200", "404")
holes = [e for e in want if not answered(rows.get(e))]
print(f"scanned {len(rows):,} of {len(want):,}; without an answer: {len(holes):,}")
if len(holes) > MAX_HOLES:
    print(f"REFUSING: {len(holes):,} files have no answer (limit {MAX_HOLES}). "
          "Re-run the failed jobs (gh run rerun <id> --failed); this step runs again after them.")
    sys.exit(3)

fields = ["efta", "dataset", "status", "content_length", "actual_bytes", "sha256",
          "content_type", "last_modified", "carried_from_baseline"]
carried = 0
with gzip.open(os.path.join(out, "hashes.csv.gz"), "wt", newline="") as f:
    w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
    w.writeheader()
    for e in want:
        r = rows.get(e)
        if not answered(r) and e in base:
            r = dict(base[e], carried_from_baseline="1"); carried += 1
        w.writerow(dict(r or {"efta": e}, carried_from_baseline=(r or {}).get("carried_from_baseline", "")))

changes = []
for e in want:
    n, b = rows.get(e), base.get(e)
    if not (n and b and b.get("status") == "200" and b.get("sha256")):
        continue
    if n.get("status") == "200" and n.get("sha256") and n["sha256"] != b["sha256"]:
        changes.append(dict(efta=e, dataset=n["dataset"], change="replaced", old_sha256=b["sha256"],
                            new_sha256=n["sha256"], last_modified=n["last_modified"]))
    elif n.get("status") == "404":
        changes.append(dict(efta=e, dataset=n["dataset"], change="now_404", old_sha256=b["sha256"],
                            new_sha256="", last_modified=""))
with open(os.path.join(out, "changes.csv"), "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=["efta", "dataset", "change", "old_sha256", "new_sha256", "last_modified"])
    w.writeheader(); w.writerows(changes)

pdfs = {os.path.basename(p)[:-4]: p for p in glob.glob(os.path.join(art, "**", "changed", "*.pdf"), recursive=True)}
replaced = [c for c in changes if c["change"] == "replaced"]
missing_pdf = [c["efta"] for c in replaced if c["efta"] not in pdfs]
part, size, tf = 0, 0, None
for c in replaced:
    p = pdfs.get(c["efta"])
    if not p:
        continue
    if tf is None or size + os.path.getsize(p) > PART:
        if tf: tf.close()
        part += 1; size = 0
        tf = tarfile.open(os.path.join(out, f"changed-{part:02d}.tar"), "w")
    tf.add(p, arcname=c["efta"] + ".pdf"); size += os.path.getsize(p)
if tf: tf.close()

st = Counter(r.get("status") for r in rows.values())
days = Counter(c["last_modified"][5:16] for c in replaced)
summary = "\n".join([
    f"Files in manifest: {len(want):,}. Scanned: {len(rows):,}. "
    f"No answer this time: {len(holes):,} (their baseline row is carried forward: {carried:,}).",
    "Status: " + ", ".join(f"{k} {v:,}" for k, v in st.most_common()),
    "",
    f"**Replaced since the previous release: {len(replaced):,}.** Now 404: {len(changes) - len(replaced):,}.",
    f"Changed PDFs attached: {len(replaced) - len(missing_pdf):,} in {part} tar file(s)."
    + (f" Not attached (no copy kept): {len(missing_pdf):,}." if missing_pdf else ""),
    "",
    "By DOJ Last-Modified date: " + (", ".join(f"{d} {n}" for d, n in sorted(days.items())) or "none"),
    "",
    "A hash change is not by itself a redaction change: compare the pages (TRAPS.md in the handover pack).",
])
open(os.path.join(out, "SUMMARY.md"), "w").write(summary + "\n")
print(summary)
