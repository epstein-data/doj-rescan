#!/usr/bin/env python3
"""Merge all result chunks into a single CSV with summary stats.

Usage:
  1. Download all artifacts from GitHub Actions into a folder
  2. python merge_results.py <artifacts_folder> [output.csv]
"""
import csv, glob, os, sys
from collections import Counter

folder = sys.argv[1] if len(sys.argv) > 1 else "artifacts"
output = sys.argv[2] if len(sys.argv) > 2 else "merged_results.csv"

all_rows = []
files = sorted(glob.glob(os.path.join(folder, "**", "results_*.csv"), recursive=True))
print(f"Found {len(files)} result files in {folder}/")

for fp in files:
    with open(fp) as f:
        reader = csv.DictReader(f)
        for row in reader:
            all_rows.append(row)

# Dedupe by efta (keep first)
seen = set()
deduped = []
for row in all_rows:
    if row["efta"] not in seen:
        seen.add(row["efta"])
        deduped.append(row)

fieldnames = ["efta", "dataset", "status", "content_length", "actual_bytes",
              "sha256", "content_type", "last_modified"]

with open(output, "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=fieldnames)
    w.writeheader()
    w.writerows(deduped)

print(f"\nMerged {len(deduped):,} unique results to {output}")

# Status breakdown
c = Counter(r["status"] for r in deduped)
print("\nStatus breakdown:")
for k, v in c.most_common():
    print(f"  {k}: {v:,}")

# Size stats for 200s
ok_rows = [r for r in deduped if r["status"] == "200"]
if ok_rows:
    total_bytes = sum(int(r.get("actual_bytes", 0) or 0) for r in ok_rows)
    with_sha256 = sum(1 for r in ok_rows if r.get("sha256"))
    print(f"\n200 OK docs: {len(ok_rows):,}")
    print(f"  Total bytes downloaded: {total_bytes:,} ({total_bytes/1e9:.2f} GB)")
    print(f"  With SHA-256 hash: {with_sha256:,}")

# Flag age_gate failures
age_gate = [r for r in deduped if r["status"] == "age_gate"]
if age_gate:
    print(f"\nWARNING: {len(age_gate):,} age_gate failures (cookie expired mid-run)")

errors = [r for r in deduped if str(r["status"]).startswith("error")]
if errors:
    print(f"\nErrors: {len(errors):,}")
    ec = Counter(r["status"] for r in errors)
    for k, v in ec.most_common(10):
        print(f"  {k}: {v}")
