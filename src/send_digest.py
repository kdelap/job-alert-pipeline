"""
send_digest.py

Expects to run right after scrape_and_filter.py, reading its output file
(data/latest_run_matches.json). Emails a summary of any new job matches
found in that run to yourself via Gmail SMTP. If there are no matches,
does nothing.
"""

import json
import os
import smtplib
from collections import defaultdict
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape
from pathlib import Path

from dotenv import load_dotenv

# ── Paths ──────────────────────────────────────────────────────────────────────
ROOT = Path(__file__).parent.parent
DATA = ROOT / "data"
LATEST_RUN_FILE = DATA / "latest_run_matches.json"

# ── Constants ──────────────────────────────────────────────────────────────────
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 587


def load_matches() -> list[dict]:
    """Load matches from LATEST_RUN_FILE. Returns [] if missing, empty, or invalid."""
    if not LATEST_RUN_FILE.exists():
        return []
    with open(LATEST_RUN_FILE) as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError:
            return []
    if not isinstance(data, list):
        return []
    return data


def build_email_html(matches: list[dict]) -> str:
    """Build a simple, readable HTML body grouping matches by company."""
    by_company: dict[str, list[dict]] = defaultdict(list)
    for match in matches:
        company = match.get("company", "Unknown company")
        by_company[company].append(match)

    sections = []
    for company in sorted(by_company):
        rows = []
        for m in by_company[company]:
            title = escape(m.get("job_title", "Untitled role"))
            reason = escape(m.get("one_line_reason", ""))
            hint = m.get("url_or_location_hint", "")

            row = f"<p style='margin: 0 0 4px 0;'><strong>{title}</strong></p>"
            if reason:
                row += f"<p style='margin: 0 0 4px 0;'>{reason}</p>"
            if hint:
                if hint.startswith("http://") or hint.startswith("https://"):
                    safe_hint = escape(hint)
                    row += f"<p style='margin: 0 0 12px 0;'><a href='{safe_hint}'>{safe_hint}</a></p>"
                else:
                    row += f"<p style='margin: 0 0 12px 0; color: #555;'>{escape(hint)}</p>"
            rows.append(row)

        sections.append(
            f"<h3 style='margin: 20px 0 8px 0;'>{escape(company)}</h3>" + "".join(rows)
        )

    return (
        "<html><body style='font-family: Arial, sans-serif; font-size: 14px; color: #222;'>"
        f"<p>{len(matches)} new job match(es) found:</p>"
        + "".join(sections)
        + "</body></html>"
    )


def send_digest_email(gmail_address: str, gmail_app_password: str, matches: list[dict]) -> None:
    subject = f"Job Search Digest: {len(matches)} new match(es) found"
    html_body = build_email_html(matches)

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = gmail_address
    msg["To"] = gmail_address
    msg.attach(MIMEText(html_body, "html"))

    with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
        server.starttls()
        server.login(gmail_address, gmail_app_password)
        server.sendmail(gmail_address, [gmail_address], msg.as_string())


def main() -> None:
    load_dotenv(ROOT / ".env")
    gmail_address = os.environ.get("GMAIL_ADDRESS")
    gmail_app_password = os.environ.get("GMAIL_APP_PASSWORD")
    if gmail_app_password:
        # Google displays app passwords as "abcd efgh ijkl mnop" for readability,
        # but the real credential has no spaces - strip all whitespace (including
        # non-breaking spaces that copy/paste from the Google UI can introduce).
        gmail_app_password = "".join(gmail_app_password.split())

    matches = load_matches()
    if not matches:
        return

    if not gmail_address or not gmail_app_password:
        print("Error: GMAIL_ADDRESS and/or GMAIL_APP_PASSWORD not set in .env")
        return

    try:
        send_digest_email(gmail_address, gmail_app_password, matches)
    except Exception as exc:
        print(f"Failed to send job digest email: {exc}")
    else:
        print(f"Sent job digest email with {len(matches)} match(es) to {gmail_address}")


if __name__ == "__main__":
    main()
