# job-alert-pipeline

A scheduled pipeline that monitors company career pages directly, filters new postings against your own criteria using Claude, and emails you when something matches — instead of relying on job board aggregators that are slow, noisy, or missing listings entirely.

I built this after noticing that senior-level roles rarely surface reliably on LinkedIn or Indeed — companies often post them straight to their own careers page first, if at all. This watches a specific list of companies you actually care about, so you find out the week something opens instead of a month later.

## How it works

```
GitHub Actions (weekly cron)
        │
        ▼
Playwright (headless Chromium) → renders each career page, JS included
        │
        ▼
BeautifulSoup → strips nav/scripts, extracts visible text
        │
        ▼
Claude API → filters extracted text against your criteria.txt
        │
        ▼
seen_jobs.json → deduplicates against prior runs (only new matches survive)
        │
        ▼
Gmail SMTP → sends a digest email, only if something new was found
```

The whole thing runs on GitHub's infrastructure on a schedule — no server to maintain, nothing running on your own machine.

## Why Playwright, not just `requests`

Most modern career pages (Workday, iCIMS, and most custom-built ATS platforms) render job listings via JavaScript after the initial page load. A plain HTTP request only sees the empty shell before that JS runs. Playwright drives an actual headless browser, waits for the page to render, then hands the fully-populated HTML to BeautifulSoup for extraction.

This matters in practice: across a real 23-company test list, roughly a quarter of career pages returned blank or boilerplate-only content under plain `requests`, and rendered correctly once switched to Playwright.

## Known limitations

Some sites actively resist this kind of monitoring, and the pipeline is built to fail gracefully rather than fight them:

- **Bot/CAPTCHA detection** (seen on some Workday-hosted pages) — no URL fix solves this; these sites are deliberately blocking automated traffic, and the right move is to leave them out rather than try to evade the defense.
- **Content locked inside iframes** (some iCIMS embeds) — the outer page's extracted text won't include what's rendered inside the iframe.
- **Pages requiring interaction before results load** (e.g. selecting a location from a dropdown before job listings populate) — these need a URL that already encodes the filter, if the ATS supports that; otherwise, skip them.

Rather than build increasingly fragile workarounds for these cases, the pipeline just excludes them and documents why (see the comments in `data/companies.yaml`).

## Setup

**1. Clone and install dependencies**

```bash
git clone https://github.com/YOUR_USERNAME/job-alert-pipeline.git
cd job-alert-pipeline
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

**2. Set your criteria**

Edit `data/criteria.txt` — plain English, written like a briefing to a recruiter. This is sent to Claude alongside each page's extracted text.

**3. Set your target companies**

Edit `data/companies.yaml` — company name + careers page URL. See the file's comments for tips on finding a URL that returns real listings on first load, and how to spot pages that won't work well (JS shells, iframes, interaction-gated results).

**4. Configure credentials**

Create a `.env` file (never committed — see `.gitignore`):

```
ANTHROPIC_API_KEY=your_key_here
GMAIL_ADDRESS=you@gmail.com
GMAIL_APP_PASSWORD=your_16_char_app_password
```

Gmail app passwords are generated at [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords) — a separate, revocable credential just for scripts, distinct from your real password.

**5. Run it locally to test**

```bash
python src/scrape_and_filter.py --debug
python src/send_digest.py
```

The `--debug` flag prints a preview of extracted text per company — useful for confirming a URL actually returns job content before trusting it in the schedule.

**6. Automate it**

The included GitHub Actions workflow (`.github/workflows/weekly-job-search.yml`) runs this weekly. To use it:

1. Push this repo to your own GitHub account
2. Add `ANTHROPIC_API_KEY`, `GMAIL_ADDRESS`, and `GMAIL_APP_PASSWORD` as **repository secrets** (Settings → Secrets and variables → Actions) — these are encrypted and separate from your local `.env`
3. Adjust the cron schedule in the workflow file if you want a different day/time (note: GitHub Actions cron runs in UTC and doesn't observe daylight saving time)
4. Trigger a manual run from the Actions tab to test before trusting the schedule

## Stack

- Python 3.13
- Playwright (headless Chromium rendering)
- BeautifulSoup4 (HTML text extraction)
- Anthropic API (Claude, for criteria-based filtering)
- GitHub Actions (scheduling, via cron + `workflow_dispatch`)
- Gmail SMTP (delivery)

## License

MIT — use this however's useful to you.
