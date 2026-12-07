# Personal Job Hunter

An automated job-search pipeline for entry-level **Data Analyst / Business Analyst** roles in India.
Every morning it collects postings from company career sites, job-search APIs and job-alert emails,
removes duplicates, scores each job against my resume (with embeddings and an optional LLM step), and emails me an
Excel file of the jobs that match. It runs on GitHub Actions, costs nothing, and my laptop can stay off.

```
 Company career sites            Job-search APIs           Job-alert emails (Gmail, read-only)
 Workday · Greenhouse · Lever    Adzuna · Jooble           LinkedIn · Naukri · Indeed · Instahyre
 Ashby · SmartRecruiters · Keka                            Cutshort · Wellfound · foundit
            │                          │                              │
            └──────────────┬───────────┴──────────────────────────────┘
                           ▼
   Clean: city, India yes/no, work mode, years of experience, salary (LPA), skills
                           ▼
   Dedupe: the same job on Workday + LinkedIn + Adzuna becomes one record with every link
                           ▼
   Filter: senior titles · outside India · 3+ yrs minimum · older than 21 days
                           ▼
   AI read (Gemini, optional): experience requirement when the text is unclear
                           ▼
   Score 0-100: title 35 · skills 25 · resume similarity 20 (MiniLM embeddings) · experience 15 · location 5
                           ▼
   SQLite (private repo) → Excel report → Gmail at ~8:45 AM IST
```

## What the email looks like

**Subject:** `Job Hunter - 12 new matches (4 excellent) - 08 Dec 2026`

The body lists the top new matches with score, company, city, experience and an **Apply** button.
The attached `Job_Matches_YYYY-MM-DD.xlsx` has these sheets:

| Sheet | Contents |
|---|---|
| New Today | Jobs first seen in this run, best first |
| All Open Matches | Every matching job still open, so missed days are covered |
| Excellent Matches | Score 75+ |
| My Applications | Your tracker: status, applied date, follow-up date, notes |
| Run Summary | Jobs per source, failed sources, why jobs were dropped |

---

## Setup (about 30 minutes, once)

### 1. Two GitHub repos
- **This code** as a **public** repo (e.g. `job-hunter`). Public repos get unlimited free Actions minutes.
- A **private** repo for your data (e.g. `job-hunter-data`). Tick *Add a README file* when you create it
  (it must not be empty). The database, tracker and reports live here, so they never go public.

### 2. A token so the workflow can write to the private repo
GitHub → Settings → Developer settings → **Fine-grained personal access tokens** → Generate:
- Repository access: *Only select repositories* → `job-hunter-data`
- Permissions → Repository → **Contents: Read and write**
- Expiry: the maximum allowed (put a calendar reminder to renew it)

### 3. A Gmail App Password (sends the email and reads job alerts)
1. Turn on 2-Step Verification for your Google account.
2. Google Account → Security → **App passwords** → create one named "Job Hunter".
3. Copy the 16-character password.

### 4. Secrets and variables in the public repo
Repo → Settings → Secrets and variables → Actions.

| Type | Name | Value |
|---|---|---|
| Variable | `DATA_REPO` | `your-username/job-hunter-data` |
| Secret | `DATA_REPO_TOKEN` | token from step 2 |
| Secret | `GMAIL_ADDRESS` | your Gmail address |
| Secret | `GMAIL_APP_PASSWORD` | app password from step 3 |
| Secret | `EMAIL_TO` | where to send the report (can be the same Gmail) |
| Secret *(optional)* | `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | free at developer.adzuna.com |
| Secret *(optional)* | `JOOBLE_KEY` | free at jooble.org/api/about |
| Secret *(optional)* | `GEMINI_API_KEY` | free at aistudio.google.com |

Any optional source without a key is simply skipped and shown as "skipped" in the Run Summary.

### 5. Job alerts (the LinkedIn / Naukri coverage)
Create alerts for *Data Analyst*, *Business Analyst*, *Power BI*, 0–2 years, India, daily, on LinkedIn, Naukri,
Indeed, Instahyre and Cutshort, sent to the same Gmail. The pipeline reads the last two days of these emails
(read-only; nothing is marked as read).

### 6. First run
Actions → **Daily job hunt** → *Run workflow*. After that it runs every day at about 08:42 IST.
If a run fails completely, GitHub emails you.

---

## Tracking applications
From the GitHub website or app: Actions → **Track application** → *Run workflow* → paste the job **ID** from the
email (e.g. `3f9a1c2e`) → pick a status (`applied`, `interview`, `offer`, `rejected`, …).
Marking *applied* sets a follow-up date 7 days out. The tracker appears in the next email's *My Applications* sheet.
Public workflow logs show only the ID, never the company.

## Adding companies
Edit `config/companies.yaml`. Easiest way to fix or add many: put them under `to_discover` with their careers
page, then run Actions → **Discover company job boards**. It checks each one on GitHub, verifies the board
against the live API, and emails you the exact lines to paste in. For a company whose hiring system you don't know, add its careers page under
`to_discover` and run locally:

```bash
python -m jobhunter discover          # prints the exact YAML line for Workday / Greenhouse / Lever / Ashby / Keka
python -m jobhunter test-source workday --company "Mastercard"   # check one company before adding more
```

India tech centres of big companies mostly use **Workday**: open the careers site, copy the URL
(`https://<tenant>.<wdN>.myworkdayjobs.com/<site>`) and add `tenant`, `host` and `site`.

## Tuning the matching
Everything about you is in `config/profile.yaml`: target titles (primary analyst track and secondary data-science
track), excluded words, experience limit, cities, skills, scoring weights and the resume summary used for
semantic matching. Technical switches (sources on/off, email rules, AI limits) are in `config/settings.yaml`.

## Run locally
```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt                   # add requirements-ai.txt for embeddings
cp .env.example .env                                  # fill in what you have
python -m jobhunter run --dry-run                     # saves the email as data/reports/*.eml instead of sending
python -m pytest
```

## Project layout
```
config/            profile.yaml (you) · companies.yaml (who to watch) · settings.yaml (switches)
jobhunter/
  sources/         one file per source + discover.py (finds a company's ATS)
  pipeline/        normalize · dedupe · matcher · semantic (embeddings/TF-IDF) · llm (Gemini)
  report/          excel.py · emailer.py
  storage.py       SQLite: jobs, runs, applications
  run.py           the daily pipeline
  __main__.py      command line
tests/             76 tests; every source is tested against API-shaped sample responses
.github/workflows/ daily.yml · track.yml · discover.yml · tests.yml
```

## Design notes
- **Free by design:** public-repo Actions minutes, free API tiers, a CPU embedding model, Gmail SMTP/IMAP.
- **One broken source or company never stops the run.** Every source and company is isolated, and failures are listed
  in the Run Summary and the email.
- **Respectful collection:** only official public job APIs (the same JSON the career pages themselves load), one run
  a day, delays between requests. LinkedIn and Naukri are covered through your own alert emails, not scraping.
- **Privacy:** personal data stays in the private repo; the LLM only ever sees public job text, never the resume.
- **No double AI spend:** jobs already read by the LLM are remembered and not sent again.

## Known limits
- Keka and Workday don't document these endpoints. If either changes its response format, that source shows as
  failed in the Run Summary and the other sources carry on. Use `test-source` to check.
- Alert-email layouts change from time to time. If a site's jobs stop appearing, update the parser in
  `sources/gmail_alerts.py` using a saved copy of one of its emails.
- GitHub can delay scheduled runs at busy times, so the email may arrive a little late.
