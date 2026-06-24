# DOJ Epstein Files Rescan

Full-corpus audit of all 1,393,164 EFTA documents hosted on justice.gov. Each document is downloaded via GET request, streamed through SHA-256 hash, and metadata recorded — enabling detection of removals, restorations, re-redactions, and content changes.

## What it does

Each GitHub Actions job:
1. Launches Playwright **Firefox** to pass the DOJ age verification gate
2. Validates canary URLs (known-good must return PDF, known-fake must return 404)
3. GETs each document in its chunk, streaming the response through `hashlib.sha256`
4. Records: status code, content-length (header), actual bytes downloaded, SHA-256 hash, content-type, last-modified
5. Auto-recovers if cookies expire mid-run (re-authenticates via Playwright)
6. Uploads results CSV as a GitHub Actions artifact

Each job gets a unique Azure IP address, staying well under Akamai's per-IP rate limit.

## Running

Go to **Actions** tab > **DOJ Rescan** > **Run workflow**.

The manifest has 1,393,164 EFTAs split into 558 chunks (~2,497 per chunk). Run in batches of 20 (the max-parallel limit):

| Batch | start_chunk | end_chunk | total_chunks |
|-------|-------------|-----------|--------------|
| 1     | 0           | 20        | 558          |
| 2     | 20          | 40        | 558          |
| 3     | 40          | 60        | 558          |
| ...   | ...         | ...       | 558          |
| 28    | 540         | 558       | 558          |

Each batch takes ~20-30 minutes. Full corpus scan: ~28 batches over a few hours.

## Collecting results

Download all artifacts, unzip into a folder, then:

```bash
python3 merge_results.py artifacts/ final_results.csv
```

This produces a single deduplicated CSV with status breakdown and size statistics.

## Comparing against local corpus

After merging, compare SHA-256 hashes and sizes against the local database to find:
- **Newly removed** (was 200, now 404)
- **Restored** (was 404, now 200)
- **Content changed** (same URL, different SHA-256/size — re-redacted or modified)
- **Size mismatches** (header content-length vs actual bytes — truncated or corrupted)

## Previous results

- **Feb 2026 scan**: 67,784 confirmed 404s, 23,989 size mismatches, ~64,259 estimated genuinely removed
- **Post-scan**: DOJ restored all ~64,259 previously removed documents
- This rescan verifies current state and establishes a new SHA-256 baseline

## Rate limits

- Akamai enforces ~3,000 requests per IP. Each chunk is ~2,497 docs — safely under the limit.
- If a job gets blocked (age_gate or 403 responses), it automatically refreshes cookies via Playwright.
- After 5 consecutive blocks without recovery, the job stops gracefully and uploads partial results.

## Files

| File | Description |
|------|-------------|
| `rescan.py` | Main scan script (chunk-based, GET+stream+SHA-256) |
| `get_cookies.py` | Standalone cookie acquisition via Playwright Firefox |
| `merge_results.py` | Merge chunk CSVs into single results file |
| `manifest.csv` | 1,393,164 EFTAs with dataset numbers |
| `.github/workflows/rescan.yml` | GitHub Actions workflow |
