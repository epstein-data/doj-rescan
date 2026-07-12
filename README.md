# DOJ Epstein Files Rescan

Full-corpus audit of all 1,393,164 EFTA documents hosted on justice.gov. Each document is downloaded via GET request, streamed through SHA-256 hash, and metadata recorded — enabling detection of removals, restorations, re-redactions, and content changes.

## What it does

Each GitHub Actions job:
1. Passes the DOJ age gate with a static `justiceGovAgeVerified=true` cookie (Playwright **Firefox** is a fallback if canaries fail on the static cookie)
2. Validates canary URLs (known-good in DataSet and Court Records folders must return PDF, known-fake must return 404)
3. GETs each document in its chunk, streaming the response through `hashlib.sha256`
4. Records: status code, content-length (header), actual bytes downloaded, SHA-256 hash, content-type, last-modified
5. Auto-recovers if blocked mid-run (re-authenticates via Playwright)
6. Uploads results CSV as a GitHub Actions artifact

### URL resolution

The manifest has an optional `url` column. When set, it is used verbatim; otherwise the URL is built as `DataSet {dataset}/{efta}.pdf`. This matters because the 12,223 documents above EFTA02731783 (the January 30, 2026 release) do **not** live in a DataSet folder — they are spread across 77 `Court Records/<case name>/` folders. The June 24, 2026 run reported all of them as 404 because it only tried the DataSet 12 URL; the manifest now carries their real URLs (recovered from the epstein-data.com corpus DB and verified against justice.gov).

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
| `manifest.csv` | 1,393,164 EFTAs with dataset numbers and explicit URLs for Court Records documents |
| `.github/workflows/rescan.yml` | GitHub Actions workflow |
