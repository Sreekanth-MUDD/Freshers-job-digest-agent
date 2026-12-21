# Freshers Job Digest Agent

A compact local Windows batch application that searches public fresher job sources, analyzes openings with your local **Ollama** LLM, stores unstructured results in **MongoDB** (with SQLite fallback/deduplication), logs blocked/login-gated sites to `blocked_sources.md`, and emails a daily HTML digest.

## Key Files (Kept Minimal)

| File | Purpose |
| --- | --- |
| `job_digest.py` | Single-file batch engine (fetchers, Ollama analyzer, MongoDB/SQLite store, HTML template, blocked-source reporter, SMTP mailer) |
| `sources.json` | Editable registry of public job APIs, fresher RSS feeds, server-rendered portals, MNC pages, and news feeds |
| `blocked_sources.md` | Auto-generated each run listing login-gated, bot-protected, JS-only, or rate-limited sites (with manual links & safe alternatives) |
| `build_windows.bat` | Packages `dist\FreshersJobDigest.exe` for Windows Task Scheduler |
| `.env` / `.env.example` | Local configuration (Ollama, MongoDB, SMTP email). Keep `.env` private; never put real passwords in `.env.example`. |

## How It Works

1. **Multi-source collection (parallel + polite per-host delays):**
   - **Direct JSON APIs:** Unstop fresher jobs, Amazon India graduate roles, Bosch (SmartRecruiters), Razorpay/Zscaler/Groww/Databricks/Cloudflare/MongoDB/Stripe (Greenhouse), CRED (Lever), Salesforce/NVIDIA/Micron (Workday CXS).
   - **Server-rendered job boards:** Internshala (Hyderabad/Bengaluru/Chennai/Remote/All-India) and Shine (Hyderabad walk-ins/Bengaluru/Chennai) using `JobPosting` JSON-LD.
   - **Fresher & Drive RSS feeds:** FreshersNow, OffCampusJobs4u, FreshersCamp, FreeJobAlert, Bing News RSS, and targeted Google News RSS queries (Hyderabad walk-ins, off-campus B.Tech drives, HCLTech/TCS/Infosys/Capgemini/Cognizant/Wipro/Persistent/Coforge/Optum/Sanofi/LTIMindtree/Tech Mahindra).
   - **Best-effort / Login-gated tracking:** Naukri, Indeed, AmbitionBox, LinkedIn Guest API, Glassdoor, Foundit, TimesJobs, Apna, WorkIndia, Cutshort, Hirist, Instahyre, Wellfound. Blocked/challenge/JS-only sites are automatically recorded in `blocked_sources.md` instead of bypassed.
2. **Local LLM analysis (Ollama):** Auto-detects an installed local chat model when `OLLAMA_MODEL=auto` (e.g., `mistral:latest` or `qwen2.5:7b`) and falls back to keyword/regex enrichment if Ollama is stopped.
3. **Current-window filtering:** Keeps fresher/graduate/B.Tech/degree openings from the current week/month or with active upcoming event/application deadlines, excludes senior roles & expired drives.
4. **Storage:** Upserts jobs and run logs into local MongoDB (`mongodb://127.0.0.1:27017`, DB `job_assistant`) if running, and uses SQLite (`job_digest.sqlite3`) for duplicate/once-per-day send guards.
5. **Email Digest:** Grouped HTML template with stats header, optional AI Daily Summary, and sections for **Hyderabad Walk-ins**, **Campus & Off-Campus Drives**, **MNC & Tech Roles**, **Virtual / Remote**, and **Hiring News & Alerts**.

## Setup & Usage

1. Copy `.env.example` to `.env` (both in the repo root and beside `dist\FreshersJobDigest.exe` if using the EXE) and set:
   - `SMTP_HOST=smtp.gmail.com` (and `SMTP_PORT=587`)
   - `SMTP_USER` / `MAIL_FROM` / `MAIL_TO` (comma-separated for multiple recipients)
   - `SMTP_PASSWORD` = a **16-character Google App Password** (not your normal Gmail password)
   - `OLLAMA_MODEL=auto` (or `mistral:latest`)
2. Test without network:
   ```powershell
   python job_digest.py --self-test
   python job_digest.py --sample-preview
   ```
3. Run a live preview (writes `out\job-digest-YYYY-MM-DD.html` and `blocked_sources.md`, sends no email):
   ```powershell
   python job_digest.py
   ```
4. Send the daily email:
   ```powershell
   python job_digest.py --send
   ```
   Optional flags: `--new-only` (only unseen roles), `--force` (resend today), `--max-details 6`, `--workers 6`, `--no-ollama`, `--no-mongo`.

## Build EXE & Windows Task Scheduler

Run `build_windows.bat` to create `dist\FreshersJobDigest.exe`. Ensure `dist\sources.json` and a configured `dist\.env` sit beside the EXE.

In **Windows Task Scheduler → Create Task**:
- **Trigger:** Daily at your preferred time (e.g., 8:00 AM)
- **Action:** Start a program
- **Program:** `C:\PersonalPocs\JobAssistantAgent\dist\FreshersJobDigest.exe`
- **Arguments:** `--send`
- **Start in:** `C:\PersonalPocs\JobAssistantAgent\dist`

## Boundaries

This agent never creates fake/temporary accounts or bypasses logins, CAPTCHAs, paywalls, or rate limits. Review `blocked_sources.md` for portals that require manual login or email alerts (e.g., Naukri, LinkedIn, AmbitionBox, Indeed, Glassdoor).