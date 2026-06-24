#!/usr/bin/env python3
"""Get DOJ Epstein Files session cookies via Playwright Firefox.
Navigates through the age gate and saves cookies to doj_cookies.json.
"""
import json
from playwright.sync_api import sync_playwright

DOJ_URL = "https://www.justice.gov/epstein/files/DataSet%201/EFTA00000001.pdf"
COOKIE_FILE = "doj_cookies.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


def main():
    with sync_playwright() as p:
        browser = p.firefox.launch(headless=True)
        context = browser.new_context(user_agent=UA)
        page = context.new_page()

        age_url = "https://www.justice.gov/age-verify?destination=/epstein/files/DataSet%201/EFTA00000001.pdf"
        page.goto(age_url, wait_until="networkidle", timeout=60000)

        for selector in [
            'button:has-text("Yes")',
            'a:has-text("Yes")',
            '#age-button-yes',
        ]:
            try:
                el = page.query_selector(selector)
                if el and el.is_visible():
                    el.click()
                    page.wait_for_load_state("networkidle", timeout=30000)
                    print(f"Clicked: {selector}")
                    break
            except Exception:
                continue
        else:
            try:
                btn = page.get_by_role("button", name="Yes")
                btn.wait_for(state="visible", timeout=10000)
                btn.click()
                page.wait_for_load_state("networkidle", timeout=30000)
            except Exception as e:
                print(f"WARNING: Could not click age gate: {e}")

        page.wait_for_timeout(2000)
        cookies = context.cookies()

        with open(COOKIE_FILE, "w") as f:
            json.dump(cookies, f, indent=2)

        cookie_dict = {c["name"]: c["value"] for c in cookies}
        print(f"Saved {len(cookies)} cookies to {COOKIE_FILE}")
        print(f"Age cookie: {'justiceGovAgeVerified' in cookie_dict}")

        # Verify
        response = page.goto(DOJ_URL, wait_until="commit", timeout=30000)
        if response:
            ct = response.headers.get("content-type", "")
            print(f"Verify: status={response.status}, content-type={ct}")
            if "pdf" in ct.lower():
                print("SUCCESS: Got real PDF response")
            else:
                print(f"WARNING: Got {ct} instead of PDF")

        browser.close()


if __name__ == "__main__":
    main()
