#!/usr/bin/env python3
"""Merge all result chunks into a single CSV.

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

# Dedupe by efta (keep first result)
seen = set()
deduped = []
for row in all_rows:
    if row["efta"] not in seen:
        seen.add(row["efta"])
        deduped.append(row)

with open(output, "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=["efta", "dataset", "status", "content_length", "content_type", "last_modified"])
    w.writeheader()
    w.writerows(deduped)

print(f"Merged {len(deduped):,} unique results to {output}")

c = Counter(r["status"] for r in deduped)
for k, v in c.most_common():
    print(f"  {k}: {v:,}")
