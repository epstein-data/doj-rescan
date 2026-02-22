# DOJ Epstein Files Rescan

Scans previously-flagged documents on justice.gov to verify which are truly 404 vs restored.

## Setup

1. Create a private repo, push this folder as the root
2. `manifest.csv` contains 90,100 EFTAs to check (78K flagged minus 6K already confirmed restored)

## Running

Go to Actions tab > "DOJ Rescan" > Run workflow:

- **start_chunk**: First chunk (0-based). Start with `0`.
- **end_chunk**: Last chunk (exclusive). Use `20` for the first batch.
- **total_chunks**: Keep at `80`.

Each run processes `end - start` chunks in parallel (max 20 concurrent).
Run 4 batches to cover all 80 chunks:
- Batch 1: start=0, end=20
- Batch 2: start=20, end=40
- Batch 3: start=40, end=60
- Batch 4: start=60, end=80

## Collecting results

Download all artifacts, unzip into a folder, then:

```bash
python3 merge_results.py artifacts/ final_results.csv
```

## How it works

Each job:
1. Installs Playwright + Chromium
2. Runs `get_cookies.py` to pass the DOJ age gate
3. Validates canaries (known-good must return PDF, known-fake must return 404)
4. HEADs each document, checking `content-type: application/pdf` (not just status code)
5. Uploads results as artifact

Each job gets a unique Azure IP. If one gets blocked, only that chunk fails.
