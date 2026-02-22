#!/usr/bin/env python3
"""Get DOJ Epstein Files session cookies via Playwright.
Navigates through the age gate and saves cookies to doj_cookies.json.
"""
import json
from playwright.sync_api import sync_playwright

DOJ_URL = "https://www.justice.gov/epstein/files/DataSet%201/EFTA00000001.pdf"
COOKIE_FILE = "doj_cookies.json"


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
        page = context.new_page()

        # Navigate to a known EFTA - will hit age gate
        page.goto(DOJ_URL, wait_until="networkidle", timeout=60000)

        # Check if we hit the age gate
        content = page.content()
        if "age-verify" in page.url or "age" in content.lower():
            # Click through age verification
            try:
                # Look for the "I am over 18" or similar button
                buttons = page.query_selector_all("button, a.btn, input[type=submit]")
                for btn in buttons:
                    text = btn.inner_text().lower() if btn.inner_text() else ""
                    if any(w in text for w in ["enter", "agree", "yes", "over 18", "continue", "accept"]):
                        btn.click()
                        page.wait_for_load_state("networkidle", timeout=30000)
                        break
                else:
                    # Try clicking any prominent button
                    page.click("button:visible", timeout=10000)
                    page.wait_for_load_state("networkidle", timeout=30000)
            except Exception as e:
                print(f"Age gate interaction: {e}")

        # Wait a moment for cookies to settle
        page.wait_for_timeout(2000)

        # Save cookies
        cookies = context.cookies()
        with open(COOKIE_FILE, "w") as f:
            json.dump(cookies, f, indent=2)

        print(f"Saved {len(cookies)} cookies to {COOKIE_FILE}")

        # Verify we can actually reach a PDF
        response = page.goto(DOJ_URL, wait_until="commit", timeout=30000)
        if response:
            ct = response.headers.get("content-type", "")
            print(f"Verification: status={response.status}, content-type={ct}")
            if "pdf" in ct.lower():
                print("SUCCESS: Got real PDF response")
            else:
                print(f"WARNING: Got {ct} instead of PDF")

        browser.close()


if __name__ == "__main__":
    main()
