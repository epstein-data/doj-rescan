#!/usr/bin/env python3
"""DOJ Epstein Files rescan - one chunk at a time.

Usage: python rescan.py <chunk_index> <total_chunks> <manifest_csv>
Outputs: results_<chunk>.csv
"""
import csv, json, os, subprocess, sys, time, requests

CANARIES_GOOD = [
    ("EFTA00000001", 1),  # DS1, known good
    ("EFTA00003200", 2),  # DS2
    ("EFTA00009700", 8),  # DS8
]
CANARIES_BAD_EFTA = "EFTA99999999"  # Must return 404

COOKIE_FILE = "doj_cookies.json"
RESULTS_FILE = None
DOJ_BASE = "https://www.justice.gov/epstein/files/DataSet%20{ds}/{efta}.pdf"


def get_cookies():
    """Run Playwright to pass age gate and get session cookies."""
    print("Getting DOJ cookies via Playwright...")
    result = subprocess.run(
        ["python3", "get_cookies.py"],
        capture_output=True, text=True, timeout=120
    )
    if result.returncode != 0:
        print(f"Cookie script failed: {result.stderr}")
        return None

    with open(COOKIE_FILE) as f:
        cookies = json.load(f)

    cookie_dict = {}
    for c in cookies:
        cookie_dict[c["name"]] = c["value"]
    return cookie_dict


def head_check(efta, ds, cookies, session):
    """HEAD request with proper validation."""
    url = DOJ_BASE.format(ds=ds, efta=efta)
    try:
        r = session.head(url, timeout=30, allow_redirects=True)
        ct = r.headers.get("content-type", "")
        cl = r.headers.get("content-length", "")
        lm = r.headers.get("last-modified", "")

        # Real PDF = 200 + application/pdf + content-length > 0
        if r.status_code == 200 and "pdf" in ct.lower():
            return 200, cl, ct, lm
        elif r.status_code == 200 and "text/html" in ct.lower():
            # Age gate or error page - NOT a real 200
            return "age_gate", cl, ct, lm
        elif r.status_code == 404:
            return 404, cl, ct, lm
        elif r.status_code == 403:
            return 403, cl, ct, lm
        else:
            return r.status_code, cl, ct, lm
    except Exception as e:
        return f"error:{type(e).__name__}", "", "", ""


def validate_canaries(cookies, session):
    """Check known-good and known-bad URLs to verify session is working."""
    good_count = 0
    for efta, ds in CANARIES_GOOD:
        status, cl, ct, _ = head_check(efta, ds, cookies, session)
        if status == 200:
            good_count += 1
            print(f"  Canary {efta}: 200 OK ({cl} bytes, {ct})")
        else:
            print(f"  Canary {efta}: {status} FAIL")

    # Check that a fake EFTA returns 404
    bad_status, _, _, _ = head_check(CANARIES_BAD_EFTA, 9, cookies, session)
    bad_ok = bad_status == 404
    print(f"  Canary {CANARIES_BAD_EFTA} (fake): {bad_status} {'OK' if bad_ok else 'FAIL'}")

    if good_count < 2 or not bad_ok:
        print(f"Canary check FAILED: {good_count}/3 good, bad={'OK' if bad_ok else 'FAIL'}")
        return False

    print(f"Canary check PASSED: {good_count}/3 good, bad=OK")
    return True


def load_chunk(manifest_path, chunk_index, total_chunks):
    """Load this job's chunk of the manifest."""
    with open(manifest_path) as f:
        reader = csv.DictReader(f)
        all_rows = list(reader)

    chunk_size = len(all_rows) // total_chunks + 1
    start = chunk_index * chunk_size
    end = min(start + chunk_size, len(all_rows))
    chunk = all_rows[start:end]
    print(f"Chunk {chunk_index}/{total_chunks}: rows {start}-{end} ({len(chunk)} docs)")
    return chunk


def main():
    chunk_index = int(sys.argv[1])
    total_chunks = int(sys.argv[2])
    manifest_path = sys.argv[3]

    global RESULTS_FILE
    RESULTS_FILE = f"results_{chunk_index:03d}.csv"

    # Load manifest chunk
    chunk = load_chunk(manifest_path, chunk_index, total_chunks)
    if not chunk:
        print("Empty chunk, exiting")
        return

    # Get cookies
    cookies = get_cookies()
    if not cookies:
        print("FATAL: Could not get cookies")
        sys.exit(1)

    # Create session with cookies
    session = requests.Session()
    session.cookies.update(cookies)
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    })

    # Validate canaries
    if not validate_canaries(cookies, session):
        # Try getting cookies one more time
        print("Retrying cookie acquisition...")
        cookies = get_cookies()
        if not cookies:
            print("FATAL: Could not get cookies on retry")
            sys.exit(1)
        session.cookies.update(cookies)
        if not validate_canaries(cookies, session):
            print("FATAL: Canary check failed twice")
            sys.exit(1)

    # Scan
    results = []
    blocked_count = 0

    with open(RESULTS_FILE, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["efta", "dataset", "status", "content_length", "content_type", "last_modified"])

        for i, row in enumerate(chunk):
            efta = row["efta"]
            ds = row["dataset"]

            status, cl, ct, lm = head_check(efta, ds, cookies, session)
            w.writerow([efta, ds, status, cl, ct, lm])

            if status == "age_gate" or status == 403:
                blocked_count += 1
                # If we get 5 consecutive blocks, cookies are dead
                if blocked_count >= 5:
                    print(f"  [{i}/{len(chunk)}] Blocked {blocked_count}x, refreshing cookies...")
                    cookies = get_cookies()
                    if cookies:
                        session.cookies.update(cookies)
                        if validate_canaries(cookies, session):
                            blocked_count = 0
                            continue
                    print(f"  Cannot recover session, stopping at {i}/{len(chunk)}")
                    break
            else:
                blocked_count = 0

            if (i + 1) % 100 == 0:
                n200 = sum(1 for r in results if r == 200)
                n404 = sum(1 for r in results if r == 404)
                print(f"  [{i+1}/{len(chunk)}] 200={n200} 404={n404}")

            results.append(status)
            f.flush()

    # Summary
    from collections import Counter
    c = Counter(results)
    print(f"\nDone. {len(results)} scanned.")
    for k, v in c.most_common():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
