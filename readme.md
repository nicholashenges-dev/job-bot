# Job Bot — Automated Multi-Source Job Aggregator & Application Tracker

**Job Bot** is a lightweight, self-hosted Python job search aggregator, scoring engine, and mobile-friendly application tracker. It pulls remote and hybrid engineering listings from 12+ job boards and direct ATS feeds, filters out noise using strict customizable rules, deduplicates results in PostgreSQL or SQLite, sends mobile push alerts via `ntfy.sh`, and provides a password-protected Flask web dashboard.

---

## Features

* **12+ Aggregated Sources:**
  * **Job Boards & APIs:** RemoteOK, Remotive, Jobicy, We Work Remotely (direct ATS links only), Himalayas, Working Nomads, Arbeitnow, and JSearch (Google for Jobs via RapidAPI).
  * **Direct ATS Feeds:** Greenhouse, Lever, Ashby, and Workable.
* **Strict Quality Filtering (`search.py`):**
  * **Location & Hybrid Enforcement:** Blocks non-US remote listings, foreign currencies/timezones, non-local on-site/hybrid requirements, and jobs exceeding your maximum weekly office days (`max_office_days`).
  * **Role & Degree Filtering:** Excludes native mobile, non-coding compliance/regulatory roles, student internships/co-ops, customer-facing/support/sales roles, non-W-2 contracts, and hard college-degree requirements (when `require_no_degree` is enabled).
  * **Experience & URL Validation:** Blocks roles exceeding your maximum years of experience (`max_required_years_experience`), stale postings (>14 days old), and unusable career cover pages or third-party resume-builder funnels.
* **Custom Weighted Scoring:** Scores every matching listing using title keywords, resume skills, builder/greenfield signals, and negative penalty keywords.
* **Dual Database Support (`tracker.py`):** Works out of the box with local SQLite (`jobs.db`) or cloud PostgreSQL (such as Neon) via `database_url`, including automatic 21-day archiving of unapplied listings and single-active-application-per-company filtering.
* **Mobile Alerts & Web Dashboard (`dashboard.py`):** Sends top-match push notifications via `ntfy.sh` and serves a mobile-friendly Flask dashboard to update statuses (`New`, `Applied`, `Interview`, `Rejected`, `Archived`) and save notes.

---

## Quick Local Setup

1. **Clone the repository:**
   ```bash
   git clone https://github.com
   cd job-bot
   ```

2. **Create and activate a virtual environment:**
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .venv\Scripts\Activate.ps1
   # macOS / Linux:
   source .venv/bin/activate
   ```

3. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

4. **Configure `config.json`:**
   Copy `config.example.json` to `config.json` and customize your search queries, target companies, keywords, `ntfy_topic`, and `dashboard_password` (leave `database_url` blank to use local SQLite):
   ```bash
   cp config.example.json config.json
   ```

5. **Run a scan and launch the dashboard:**
   ```bash
   python search.py
   python dashboard.py
   ```
   Open `http://127.0.0.1:5000` in your browser.

---

## Cloud Automation & Hosting (Optional)

* **Scheduled Scans (GitHub Actions):** Store the contents of your `config.json` in a GitHub repository secret named `CONFIG_JSON` to run `python search.py` automatically on a schedule.
* **Cloud Dashboard (Render + Neon):** Set `DATABASE_URL` (PostgreSQL connection string) and `CONFIG_JSON` in your host's environment variables and start the web service with:
  ```bash
  gunicorn --timeout 120 dashboard:app
  ```

---

## License

This project is licensed under the **PolyForm Noncommercial License 1.0.0** — see the [LICENSE](LICENSE) file for full terms. You are free to use, modify, and self-host this software for personal, noncommercial purposes, provided you preserve the copyright notice. Commercial use, resale, or paid hosting is strictly prohibited.

Required Notice: Copyright 2026 Nicholas Henges (https://github.com/nicholashenges-dev/job-bot)
