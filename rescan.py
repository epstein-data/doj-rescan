#!/usr/bin/env python3
"""DOJ Epstein Files rescan — GET + stream + SHA-256.

Each chunk: Playwright Firefox for age-gate cookies, then GET each PDF,
stream the body through hashlib.sha256, record status/size/hash/headers.

Usage: python rescan.py <chunk_index> <total_chunks> <manifest_csv> [baseline_csv]
Outputs: results_<chunk>.csv
         changed/<EFTA>.pdf  -- only with a baseline: every file whose SHA-256
                                differs from the baseline's, kept as downloaded.
                                The bytes are already being read to hash them, so
                                this costs DOJ no extra requests.
Exit 2 if the chunk stopped early (blocked), so `gh run rerun --failed` redoes it.
"""
import csv, gzip, hashlib, json, os, sys, tempfile, time, traceback, requests

CANARIES_GOOD = [
    ("EFTA00000001", 1, None),
    ("EFTA00003200", 2, None),
    # NOTE: was EFTA00009700, which is a mid-document page number, not a
    # document filename — it always 404s. EFTA00009676 is DataSet 8's first doc.
    ("EFTA00009676", 8, None),
    # Court Records folder (post-DataSet-12 release) — catches folder-layout regressions
    ("EFTA02731957", 12, "https://www.justice.gov/epstein/files/Court%20Records/v.%20Indyke%2C%20No.%20119-cv-10479%20%28S.D.N.Y.%202019%29/EFTA02731957.pdf"),
]
CANARIES_BAD_EFTA = "EFTA99999999"

COOKIE_FILE = "doj_cookies.json"
DOJ_BASE = "https://www.justice.gov/epstein/files/DataSet%20{ds}/{efta}.pdf"

# The age gate accepts a self-asserted cookie; Playwright is only a fallback
# in case DOJ ever starts validating it server-side.
STATIC_COOKIES = {"justiceGovAgeVerified": "true"}
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024  # 300 MB safety cap per file
CHANGED_DIR = "changed"


def load_baseline(path, eftas):
    """{efta: sha256} for this chunk's files, from a (gzipped) results CSV."""
    if not path or not os.path.exists(path):
        return {}
    op = gzip.open if path.endswith(".gz") else open
    out = {}
    with op(path, "rt", newline="") as f:
        for row in csv.DictReader(f):
            if row["efta"] in eftas and row.get("status") == "200" and row.get("sha256"):
                out[row["efta"]] = row["sha256"]
    return out


def get_cookies():
    """Playwright Firefox to pass DOJ age gate, return cookie dict."""
    print("Getting DOJ cookies via Playwright Firefox...", flush=True)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        print(f"ERROR: Cannot import playwright: {e}", flush=True)
        return None

    try:
        with sync_playwright() as p:
            browser = p.firefox.launch(headless=True)
            context = browser.new_context(user_agent=UA)
            page = context.new_page()

            age_url = "https://www.justice.gov/age-verify?destination=/epstein/files/DataSet%201/EFTA00000001.pdf"
            print(f"  Navigating to age-verify...", flush=True)
            page.goto(age_url, wait_until="networkidle", timeout=60000)

            # Click "Yes" button
            clicked = False
            for selector in [
                'button:has-text("Yes")',
                'a:has-text("Yes")',
                'input[value="Yes"]',
                '#age-button-yes',
            ]:
                try:
                    el = page.query_selector(selector)
                    if el and el.is_visible():
                        el.click()
                        page.wait_for_load_state("networkidle", timeout=30000)
                        clicked = True
                        print(f"  Clicked: {selector}", flush=True)
                        break
                except Exception:
                    continue

            if not clicked:
                # Fallback: try get_by_role
                try:
                    btn = page.get_by_role("button", name="Yes")
                    btn.wait_for(state="visible", timeout=10000)
                    btn.click()
                    page.wait_for_load_state("networkidle", timeout=30000)
                    clicked = True
                    print("  Clicked via get_by_role", flush=True)
                except Exception as e:
                    print(f"  WARNING: Could not click age gate: {e}", flush=True)

            page.wait_for_timeout(2000)
            cookies = context.cookies()
            browser.close()

        cookie_dict = {c["name"]: c["value"] for c in cookies}
        if "justiceGovAgeVerified" not in cookie_dict:
            print(f"  ERROR: Missing justiceGovAgeVerified (got: {list(cookie_dict.keys())})", flush=True)
            return None

        print(f"  OK: {len(cookie_dict)} cookies", flush=True)
        return cookie_dict

    except Exception as e:
        print(f"ERROR in get_cookies: {e}", flush=True)
        traceback.print_exc()
        return None


def fetch_pdf(efta, ds, cookies, session, url=None, keep_if_not=None):
    """GET a PDF, stream body through SHA-256, return metadata dict.

    keep_if_not: the baseline SHA-256. If given and the new hash differs, the
    file is kept as changed/<efta>.pdf and result["kept"] is True."""
    url = url or DOJ_BASE.format(ds=ds, efta=efta)
    try:
        r = session.get(url, timeout=60, allow_redirects=True, stream=True)
        ct = r.headers.get("content-type", "")
        cl_header = r.headers.get("content-length", "")
        lm = r.headers.get("last-modified", "")

        if r.status_code == 404:
            r.close()
            return {"status": 404, "content_length": cl_header, "content_type": ct,
                    "last_modified": lm, "sha256": "", "actual_bytes": 0}

        if r.status_code == 200 and "text/html" in ct.lower():
            r.close()
            return {"status": "age_gate", "content_length": cl_header, "content_type": ct,
                    "last_modified": lm, "sha256": "", "actual_bytes": 0}

        if r.status_code != 200:
            r.close()
            return {"status": r.status_code, "content_length": cl_header, "content_type": ct,
                    "last_modified": lm, "sha256": "", "actual_bytes": 0}

        # Stream and hash
        h = hashlib.sha256()
        actual_bytes = 0
        tmp = tempfile.NamedTemporaryFile(dir=CHANGED_DIR, delete=False) if keep_if_not else None
        try:
            for chunk in r.iter_content(chunk_size=65536):
                actual_bytes += len(chunk)
                h.update(chunk)
                if tmp: tmp.write(chunk)
                if actual_bytes > MAX_DOWNLOAD_BYTES:
                    r.close()
                    return {"status": "too_large", "content_length": cl_header, "content_type": ct,
                            "last_modified": lm, "sha256": "", "actual_bytes": actual_bytes}
            r.close()
            sha = h.hexdigest()
            kept = False
            if tmp:
                tmp.close()
                if sha != keep_if_not:
                    os.replace(tmp.name, os.path.join(CHANGED_DIR, efta + ".pdf"))
                    kept = True
        finally:
            if tmp and not tmp.closed: tmp.close()
            if tmp and os.path.exists(tmp.name): os.remove(tmp.name)

        return {"status": 200, "content_length": cl_header, "content_type": ct,
                "last_modified": lm, "sha256": sha, "actual_bytes": actual_bytes, "kept": kept}

    except requests.exceptions.Timeout:
        return {"status": "error:timeout", "content_length": "", "content_type": "",
                "last_modified": "", "sha256": "", "actual_bytes": 0}
    except Exception as e:
        return {"status": f"error:{type(e).__name__}", "content_length": "", "content_type": "",
                "last_modified": "", "sha256": "", "actual_bytes": 0}


def validate_canaries(cookies, session):
    """Quick HEAD check on known-good and known-bad URLs."""
    good_count = 0
    for efta, ds, override in CANARIES_GOOD:
        url = override or DOJ_BASE.format(ds=ds, efta=efta)
        try:
            r = session.head(url, timeout=30, allow_redirects=True)
            ct = r.headers.get("content-type", "")
            if r.status_code == 200 and "pdf" in ct.lower():
                good_count += 1
                print(f"  Canary {efta}: OK", flush=True)
            else:
                print(f"  Canary {efta}: {r.status_code} {ct}", flush=True)
        except Exception as e:
            print(f"  Canary {efta}: error {e}", flush=True)

    # Check fake EFTA returns 404
    url = DOJ_BASE.format(ds=9, efta=CANARIES_BAD_EFTA)
    try:
        r = session.head(url, timeout=30, allow_redirects=True)
        bad_ok = r.status_code == 404
    except Exception:
        bad_ok = False
    print(f"  Canary fake: {'OK' if bad_ok else 'FAIL'}", flush=True)

    passed = good_count >= 3 and bad_ok
    print(f"  Canary result: {'PASS' if passed else 'FAIL'} ({good_count}/{len(CANARIES_GOOD)} good)", flush=True)
    return passed


def load_chunk(manifest_path, chunk_index, total_chunks):
    with open(manifest_path) as f:
        all_rows = list(csv.DictReader(f))
    chunk_size = len(all_rows) // total_chunks + 1
    start = chunk_index * chunk_size
    end = min(start + chunk_size, len(all_rows))
    chunk = all_rows[start:end]
    print(f"Chunk {chunk_index}/{total_chunks}: rows {start}-{end} ({len(chunk)} docs)", flush=True)
    return chunk


def main():
    chunk_index = int(sys.argv[1])
    total_chunks = int(sys.argv[2])
    manifest_path = sys.argv[3]
    baseline_path = sys.argv[4] if len(sys.argv) > 4 else None
    results_file = f"results_{chunk_index:04d}.csv"

    chunk = load_chunk(manifest_path, chunk_index, total_chunks)
    if not chunk:
        print("Empty chunk, exiting")
        return

    baseline = load_baseline(baseline_path, {r["efta"] for r in chunk})
    if baseline_path:
        os.makedirs(CHANGED_DIR, exist_ok=True)
        print(f"Baseline: {len(baseline):,} of {len(chunk):,} files have a hash to compare against", flush=True)
    kept = 0
    stopped_early = False

    # Static cookie first — the age gate accepts it without a browser.
    # Playwright is the fallback if canaries fail on the static cookie.
    cookies = dict(STATIC_COOKIES)
    session = requests.Session()
    session.cookies.update(cookies)
    session.headers.update({"User-Agent": UA})

    print("Trying static age-gate cookie...", flush=True)
    if not validate_canaries(cookies, session):
        print("Static cookie failed canaries, falling back to Playwright...", flush=True)
        cookies = None
        for attempt in range(3):
            cookies = get_cookies()
            if cookies:
                break
            print(f"Cookie attempt {attempt+1}/3 failed, waiting 5s...", flush=True)
            time.sleep(5)

        if not cookies:
            print("FATAL: Could not get cookies after 3 attempts", flush=True)
            sys.exit(1)

        session.cookies.update(cookies)
        if not validate_canaries(cookies, session):
            print("FATAL: Canary check failed on both cookie methods", flush=True)
            sys.exit(1)

    # Scan with GET + stream + hash
    fieldnames = ["efta", "dataset", "status", "content_length", "actual_bytes",
                  "sha256", "content_type", "last_modified"]
    blocked_streak = 0
    status_counts = {}

    with open(results_file, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()

        for i, row in enumerate(chunk):
            efta = row["efta"]
            ds = row["dataset"]
            result = fetch_pdf(efta, ds, cookies, session, url=row.get("url") or None,
                               keep_if_not=baseline.get(efta))
            kept += bool(result.get("kept"))

            w.writerow({
                "efta": efta,
                "dataset": ds,
                "status": result["status"],
                "content_length": result["content_length"],
                "actual_bytes": result["actual_bytes"],
                "sha256": result["sha256"],
                "content_type": result["content_type"],
                "last_modified": result["last_modified"],
            })

            st = str(result["status"])
            status_counts[st] = status_counts.get(st, 0) + 1

            # Handle blocks
            if st in ("age_gate", "403"):
                blocked_streak += 1
                if blocked_streak >= 5:
                    print(f"  [{i}/{len(chunk)}] Blocked {blocked_streak}x, refreshing cookies...", flush=True)
                    cookies = get_cookies()
                    if cookies:
                        session.cookies.update(cookies)
                        if validate_canaries(cookies, session):
                            blocked_streak = 0
                            continue
                    print(f"  Cannot recover, stopping at {i}/{len(chunk)}", flush=True)
                    stopped_early = True
                    break
            else:
                blocked_streak = 0

            if (i + 1) % 100 == 0:
                elapsed_mb = sum(r.get("actual_bytes", 0) for r in [result]) / 1e6
                print(f"  [{i+1}/{len(chunk)}] " +
                      " ".join(f"{k}={v}" for k, v in sorted(status_counts.items())),
                      flush=True)
            f.flush()

    print(f"\nDone: {sum(status_counts.values())} scanned", flush=True)
    for k, v in sorted(status_counts.items(), key=lambda x: -x[1]):
        print(f"  {k}: {v:,}", flush=True)
    if baseline_path:
        print(f"  changed since baseline (kept in {CHANGED_DIR}/): {kept:,}", flush=True)
    if stopped_early:
        sys.exit(2)


if __name__ == "__main__":
    main()
