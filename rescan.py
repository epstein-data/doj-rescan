#!/usr/bin/env python3
"""DOJ Epstein Files rescan - one chunk at a time.

Usage: python rescan.py <chunk_index> <total_chunks> <manifest_csv>
Outputs: results_<chunk>.csv
"""
import csv, json, os, sys, time, traceback, requests

CANARIES_GOOD = [
    ("EFTA00000001", 1),  # DS1, known good
    ("EFTA00003200", 2),  # DS2
    ("EFTA00009700", 8),  # DS8
]
CANARIES_BAD_EFTA = "EFTA99999999"  # Must return 404

COOKIE_FILE = "doj_cookies.json"
RESULTS_FILE = None
DOJ_BASE = "https://www.justice.gov/epstein/files/DataSet%20{ds}/{efta}.pdf"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


def get_cookies():
    """Use Playwright to pass DOJ age gate and get session cookies."""
    print("Getting DOJ cookies via Playwright...", flush=True)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        print(f"ERROR: Cannot import playwright: {e}", flush=True)
        return None

    try:
        with sync_playwright() as p:
            print("  Launching browser...", flush=True)
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(user_agent=UA)
            page = context.new_page()

            # Try two approaches:
            # 1. Navigate directly to age-verify URL (skips Akamai redirect issues)
            # 2. If that fails, try the PDF URL approach
            age_verify_url = "https://www.justice.gov/age-verify?destination=/epstein/files/DataSet%201/EFTA00000001.pdf"
            target_url = "https://www.justice.gov/epstein/files/DataSet%201/EFTA00000001.pdf"

            print(f"  Navigating to age-verify URL...", flush=True)
            page.goto(age_verify_url, wait_until="networkidle", timeout=60000)

            current_url = page.url
            print(f"  Current URL: {current_url}", flush=True)

            # Debug: dump page content
            content = page.content()
            print(f"  Page length: {len(content)} chars", flush=True)
            print(f"  Page title: {page.title()}", flush=True)
            # Print first 500 chars of visible text
            text_content = page.inner_text("body")[:500] if page.query_selector("body") else "NO BODY"
            print(f"  Page text (first 500): {text_content}", flush=True)

            # Try to find and click "Yes" button
            clicked = False
            try:
                yes_btn = page.get_by_role("button", name="Yes")
                yes_btn.wait_for(state="visible", timeout=10000)
                print("  Found 'Yes' button, clicking...", flush=True)
                yes_btn.click()
                page.wait_for_load_state("networkidle", timeout=30000)
                print(f"  After click URL: {page.url}", flush=True)
                clicked = True
            except Exception as e:
                print(f"  No 'Yes' button via get_by_role: {e}", flush=True)

            if not clicked:
                # Try the PDF URL directly (may trigger different redirect)
                print(f"  Trying PDF URL directly...", flush=True)
                page.goto(target_url, wait_until="networkidle", timeout=60000)
                print(f"  URL after PDF navigate: {page.url}", flush=True)
                try:
                    yes_btn = page.get_by_role("button", name="Yes")
                    yes_btn.wait_for(state="visible", timeout=10000)
                    yes_btn.click()
                    page.wait_for_load_state("networkidle", timeout=30000)
                    print(f"  After click URL: {page.url}", flush=True)
                    clicked = True
                except Exception as e2:
                    print(f"  Still no 'Yes' button: {e2}", flush=True)
                    # Last resort: dump all buttons on page
                    buttons = page.query_selector_all("button")
                    print(f"  Found {len(buttons)} buttons:", flush=True)
                    for i, btn in enumerate(buttons[:10]):
                        try:
                            txt = btn.inner_text()
                            print(f"    Button {i}: '{txt}'", flush=True)
                        except:
                            print(f"    Button {i}: (cannot read text)", flush=True)

            page.wait_for_timeout(2000)

            # Save cookies
            cookies = context.cookies()
            with open(COOKIE_FILE, "w") as f:
                json.dump(cookies, f, indent=2)
            print(f"  Saved {len(cookies)} cookies", flush=True)

            # Print cookie names for debugging
            if cookies:
                names = [c["name"] for c in cookies]
                print(f"  Cookie names: {names}", flush=True)

            # Check if we have the key cookie
            has_age_cookie = any(c.get("name") == "justiceGovAgeVerified" for c in cookies)
            has_queue_cookie = any("QueueIT" in c.get("name", "") for c in cookies)
            print(f"  Age cookie: {has_age_cookie}, Queue cookie: {has_queue_cookie}", flush=True)

            browser.close()

        # Convert to simple dict
        with open(COOKIE_FILE) as f:
            raw = json.load(f)
        cookie_dict = {c["name"]: c["value"] for c in raw}

        if not cookie_dict:
            print("  ERROR: No cookies obtained", flush=True)
            return None

        # Must have the age verification cookie
        if "justiceGovAgeVerified" not in cookie_dict:
            print("  ERROR: Missing justiceGovAgeVerified cookie", flush=True)
            return None

        print(f"  SUCCESS: Got {len(cookie_dict)} cookies (including justiceGovAgeVerified)", flush=True)
        return cookie_dict

    except Exception as e:
        print(f"ERROR in get_cookies: {e}", flush=True)
        traceback.print_exc()
        return None


def head_check(efta, ds, cookies, session):
    """HEAD request with proper validation."""
    url = DOJ_BASE.format(ds=ds, efta=efta)
    try:
        r = session.head(url, timeout=30, allow_redirects=True)
        ct = r.headers.get("content-type", "")
        cl = r.headers.get("content-length", "")
        lm = r.headers.get("last-modified", "")

        if r.status_code == 200 and "pdf" in ct.lower():
            return 200, cl, ct, lm
        elif r.status_code == 200 and "text/html" in ct.lower():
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
            print(f"  Canary {efta}: 200 OK ({cl} bytes, {ct})", flush=True)
        else:
            print(f"  Canary {efta}: {status} FAIL", flush=True)

    bad_status, _, _, _ = head_check(CANARIES_BAD_EFTA, 9, cookies, session)
    bad_ok = bad_status == 404
    print(f"  Canary {CANARIES_BAD_EFTA} (fake): {bad_status} {'OK' if bad_ok else 'FAIL'}", flush=True)

    if good_count < 2 or not bad_ok:
        print(f"Canary check FAILED: {good_count}/3 good, bad={'OK' if bad_ok else 'FAIL'}", flush=True)
        return False

    print(f"Canary check PASSED: {good_count}/3 good, bad=OK", flush=True)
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
    print(f"Chunk {chunk_index}/{total_chunks}: rows {start}-{end} ({len(chunk)} docs)", flush=True)
    return chunk


def main():
    chunk_index = int(sys.argv[1])
    total_chunks = int(sys.argv[2])
    manifest_path = sys.argv[3]

    global RESULTS_FILE
    RESULTS_FILE = f"results_{chunk_index:03d}.csv"

    chunk = load_chunk(manifest_path, chunk_index, total_chunks)
    if not chunk:
        print("Empty chunk, exiting")
        return

    # Get cookies (try up to 3 times)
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

    session = requests.Session()
    session.cookies.update(cookies)
    session.headers.update({"User-Agent": UA})

    # Validate canaries
    if not validate_canaries(cookies, session):
        print("Retrying cookie acquisition...", flush=True)
        cookies = get_cookies()
        if not cookies:
            print("FATAL: Could not get cookies on retry", flush=True)
            sys.exit(1)
        session.cookies.update(cookies)
        if not validate_canaries(cookies, session):
            print("FATAL: Canary check failed twice", flush=True)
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
                if blocked_count >= 5:
                    print(f"  [{i}/{len(chunk)}] Blocked {blocked_count}x, refreshing cookies...", flush=True)
                    cookies = get_cookies()
                    if cookies:
                        session.cookies.update(cookies)
                        if validate_canaries(cookies, session):
                            blocked_count = 0
                            continue
                    print(f"  Cannot recover session, stopping at {i}/{len(chunk)}", flush=True)
                    break
            else:
                blocked_count = 0

            if (i + 1) % 100 == 0:
                n200 = sum(1 for r in results if r == 200)
                n404 = sum(1 for r in results if r == 404)
                print(f"  [{i+1}/{len(chunk)}] 200={n200} 404={n404}", flush=True)

            results.append(status)
            f.flush()

    from collections import Counter
    c = Counter(results)
    print(f"\nDone. {len(results)} scanned.", flush=True)
    for k, v in c.most_common():
        print(f"  {k}: {v}", flush=True)


if __name__ == "__main__":
    main()
