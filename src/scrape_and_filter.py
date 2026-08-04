"""
scrape_and_filter.py

Scrapes each company's careers page, sends the text to Claude to identify
job postings that match our criteria, deduplicates against previously seen
jobs, and prints a summary. New matches are saved to data/latest_run_matches.json
for use by a downstream email step.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

import anthropic
import yaml
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from playwright.sync_api import Browser, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

# ── Paths ──────────────────────────────────────────────────────────────────────
ROOT = Path(__file__).parent.parent
DATA = ROOT / "data"

COMPANIES_FILE = DATA / "companies.yaml"
CRITERIA_FILE = DATA / "criteria.txt"
SEEN_JOBS_FILE = DATA / "seen_jobs.json"
LATEST_RUN_FILE = DATA / "latest_run_matches.json"

# ── Constants ──────────────────────────────────────────────────────────────────
MODEL = "claude-sonnet-4-6"
MAX_PAGE_CHARS = 8000   # keeps tokens reasonable
PAGE_LOAD_TIMEOUT_MS = 15000    # max time to wait for navigation/network idle
FALLBACK_RENDER_WAIT_MS = 2500  # extra settle time if networkidle never fires
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)


# ── Helpers ────────────────────────────────────────────────────────────────────

def fetch_page_text(browser: Browser, url: str) -> str:
    """Load a URL in a headless browser and return clean visible text, truncated to MAX_PAGE_CHARS."""
    context = browser.new_context(user_agent=USER_AGENT)
    try:
        page = context.new_page()
        try:
            page.goto(url, wait_until="networkidle", timeout=PAGE_LOAD_TIMEOUT_MS)
        except PlaywrightTimeoutError:
            # Some sites never go fully idle (polling, analytics, etc.) - give JS
            # a fixed window to render instead of blocking indefinitely.
            page.wait_for_timeout(FALLBACK_RENDER_WAIT_MS)
        html = page.content()
    finally:
        context.close()

    soup = BeautifulSoup(html, "html.parser")

    # Drop tags that don't contribute readable content
    for tag in soup(["script", "style", "noscript", "head", "meta", "link"]):
        tag.decompose()

    text = soup.get_text(separator="\n")

    # Collapse runs of blank lines / leading whitespace per line
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    clean = "\n".join(lines)

    return clean[:MAX_PAGE_CHARS]


def ask_claude(client: anthropic.Anthropic, page_text: str, criteria: str, company_name: str) -> list[dict]:
    """
    Send the careers page text + criteria to Claude and parse the JSON response.

    Returns a list of dicts with keys: job_title, url_or_location_hint, one_line_reason.
    Returns an empty list on parse failure.
    """
    prompt = f"""You are reviewing a company careers page to find job postings that match specific hiring criteria.

Company: {company_name}

--- CRITERIA ---
{criteria}
--- END CRITERIA ---

--- CAREERS PAGE TEXT ---
{page_text}
--- END PAGE TEXT ---

Instructions:
- Identify any job postings on this page that match ALL of the criteria above.
- Return ONLY a JSON array (no markdown, no extra text).
- Each element must have exactly these keys:
    "job_title"           – the exact title as listed
    "url_or_location_hint" – the job URL if visible, otherwise a location or requisition hint from the page
    "one_line_reason"     – one sentence explaining why this role matches the criteria
- If no postings match, return an empty JSON array: []

JSON array:"""

    message = client.messages.create(
        model=MODEL,
        max_tokens=1024,
        messages=[{"role": "user", "content": prompt}],
    )

    raw = message.content[0].text.strip()

    # Claude occasionally wraps output in a code block; strip it if present
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)

    try:
        matches = json.loads(raw)
        if not isinstance(matches, list):
            raise ValueError("Expected a JSON array")
        return matches
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"  [warn] Could not parse Claude response for {company_name}: {exc}", file=sys.stderr)
        print(f"  [warn] Raw response: {raw[:200]}", file=sys.stderr)
        return []


def load_seen_jobs() -> set[str]:
    """
    Load the set of already-alerted job keys from seen_jobs.json.
    Keys are formatted as "Company::Job Title" (case-sensitive).
    """
    if not SEEN_JOBS_FILE.exists():
        return set()
    with open(SEEN_JOBS_FILE) as f:
        data = json.load(f)
    return {entry["key"] for entry in data}


def save_seen_jobs(seen_keys: set[str], new_entries: list[dict]) -> None:
    """
    Persist all seen job keys to seen_jobs.json, merging existing + new.
    new_entries is a list of dicts with keys: company, job_title, key.
    """
    # Read existing records (we keep the full objects for human readability)
    existing: list[dict] = []
    if SEEN_JOBS_FILE.exists():
        with open(SEEN_JOBS_FILE) as f:
            existing = json.load(f)

    existing.extend(new_entries)
    with open(SEEN_JOBS_FILE, "w") as f:
        json.dump(existing, f, indent=2)


# ── Main ───────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Print the first 500 characters of each company's extracted page text",
    )
    args = parser.parse_args()

    # Load ANTHROPIC_API_KEY from .env (silently ignored if .env doesn't exist)
    load_dotenv(ROOT / ".env")
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        sys.exit("Error: ANTHROPIC_API_KEY not set. Add it to your .env file.")

    client = anthropic.Anthropic(api_key=api_key)

    # Load companies list
    with open(COMPANIES_FILE) as f:
        config = yaml.safe_load(f)
    companies = config.get("companies", [])

    # Load filtering criteria (used in every Claude call)
    criteria = CRITERIA_FILE.read_text().strip()

    # Load previously seen jobs so we don't re-alert
    seen_keys = load_seen_jobs()

    # Accumulate new matches across all companies for the email step
    all_new_matches: list[dict] = []
    new_seen_entries: list[dict] = []  # records to persist to seen_jobs.json

    print(f"Checking {len(companies)} companies...\n")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            for company in companies:
                name = company["name"]
                url = company["url"]
                print(f"── {name}")

                # 1. Fetch the careers page
                try:
                    page_text = fetch_page_text(browser, url)
                except Exception as exc:
                    print(f"  [error] Could not fetch {url}: {exc}")
                    continue

                if args.debug:
                    print(f"  [debug] First 500 chars of extracted text:\n{page_text[:500]!r}\n")

                # 2. Ask Claude to identify matching jobs
                try:
                    matches = ask_claude(client, page_text, criteria, name)
                except Exception as exc:
                    print(f"  [error] Claude API call failed for {name}: {exc}")
                    continue

                # 3. Filter out jobs we've already seen
                new_matches = []
                for match in matches:
                    title = match.get("job_title", "").strip()
                    key = f"{name}::{title}"
                    if key not in seen_keys:
                        match["company"] = name
                        new_matches.append(match)
                        seen_keys.add(key)  # prevent duplicates within this run
                        new_seen_entries.append({"key": key, "company": name, "job_title": title})

                # 4. Print summary for this company
                if new_matches:
                    for m in new_matches:
                        print(f"  MATCH: {m['job_title']}")
                        print(f"         {m['one_line_reason']}")
                        hint = m.get("url_or_location_hint", "")
                        if hint:
                            print(f"         {hint}")
                else:
                    print("  No new matches")

                all_new_matches.extend(new_matches)
        finally:
            browser.close()

    # 5. Persist newly seen jobs so future runs skip them
    if new_seen_entries:
        save_seen_jobs(seen_keys, new_seen_entries)

    # 6. Save all new matches for the downstream email step
    with open(LATEST_RUN_FILE, "w") as f:
        json.dump(all_new_matches, f, indent=2)

    # 7. Final summary
    print(f"\n{'─' * 40}")
    print(f"Total new matches this run: {len(all_new_matches)}")
    print(f"Results saved to: {LATEST_RUN_FILE}")


if __name__ == "__main__":
    main()
