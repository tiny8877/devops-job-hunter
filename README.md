# DevOps Job Hunter

An automated job-discovery bot that finds DevOps / cloud jobs **where you can apply by emailing your CV**, scores
each one against your CV, publishes a public dashboard on GitHub Pages and pushes new matches to your phone with ntfy.

Everything runs on GitHub Actions (every 30 minutes). There is no server to keep running.

> **What it never does:** send your CV or any email, log in to LinkedIn, solve CAPTCHAs, ignore robots.txt,
> invent email addresses, or list Easy Apply / LinkedIn-only / ATS-only jobs.

---

## 1. Overview

| Step | What happens |
|---|---|
| Discover | LinkedIn public posts (via a search API), Hacker News "Who is hiring?", Remotive, Arbeitnow, Remote OK, Jobicy, Himalayas, company career pages (Greenhouse, Lever, Ashby, any HTML page with schema.org JobPosting) |
| Verify | Every posting is classified into one of 8 application methods. Only `EMAIL_APPLICATION_CONFIRMED` is shown: the text must explicitly say to send a CV/resume to an address that is literally in the text. The supporting sentence is stored as evidence. |
| Match | 0–100 score from title, skills, cloud, experience, seniority, location, projects and certifications, with matched/missing skills and an explanation. |
| Dedupe | URL, posting id, company+title+email, description hash and near-duplicate text. Rediscovered jobs update the existing record. |
| Notify | ntfy push for genuinely new qualifying jobs only, once per job. |
| Publish | Sanitised `jobs.json` + static dashboard deployed to GitHub Pages. |

### Classifications

| Classification | Meaning | Shown? |
|---|---|---|
| `EMAIL_APPLICATION_CONFIRMED` | Text explicitly says to send CV/resume/application to an address present in the text | ✅ |
| `EMAIL_CONTACT_FOUND_NOT_APPLICATION_CONFIRMED` | An email exists but only for queries, accommodations, etc. | ❌ |
| `LINKEDIN_EASY_APPLY` | "Easy Apply" marker (strict: excluded even if an email also appears) | ❌ |
| `LINKEDIN_DIRECT_APPLICATION` | Apply on LinkedIn / DM me / comment "interested" / linkedin.com/jobs URL | ❌ |
| `EXTERNAL_ATS_ONLY` | Greenhouse, Lever, Workday, Naukri, Google Forms… with no email option | ❌ |
| `NO_EMAIL_FOUND` | No address at all | ❌ |
| `EXPIRED_OR_CLOSED` | "Position filled", passed deadline, `validThrough` passed, or older than `max_post_age_days` | ❌ |
| `NEEDS_MANUAL_VERIFICATION` | Email application is mentioned but the address is missing or possibly truncated in a search snippet | ❌ |

## 2. Architecture

```
.github/workflows/job-hunter.yml   scan every 30 min -> commit to `data` branch -> deploy Pages
.github/workflows/tests.yml        pytest on every push / PR
common/        http client (timeouts, retries, robots.txt, politeness delay), JSON logging, config
scraper/       linkedin.py (search-API discovery), public_sources.py, career_pages.py, job_parser.py
engine/        cv_parser, profile_builder, search_config, skill_extractor, email_extractor,
               email_verifier, cv_matcher, job_filter, duplicate_checker, dashboard_export, pipeline
notifications/ ntfy.py
storage/       models.py, database.py (git-backed JSON)
dashboard/     index.html, style.css, app.js  (static; reads data/jobs.json)
config/        candidate_profile.json (sanitised), search_queries.json, settings.json, skills_taxonomy.json
scripts/       build_profile.py, run_scan.py, validate_data.py
tests/         63 tests with realistic fixtures (fixtures are never used as real discoveries)
```

**Branches**

* `main`: code and config only.
* `data`: created automatically by the workflow. Holds `data/jobs_db.json` (every job ever seen, used for dedup),
  `data/state.json` (per-source last run, query rotation cursor, run history) and `site/jobs.json` (public dashboard data).
  Keeping data off `main` means scan commits never clutter your code history.

## 3. Installation (local)

```bash
git clone https://github.com/<you>/devops-job-hunter.git
cd devops-job-hunter
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q
```

### Build the profile from your CV (Phase 1)

```bash
mkdir -p private && cp ~/Downloads/your_cv.pdf private/candidate_cv.pdf   # private/ is git-ignored
python -m scripts.build_profile --cv private/candidate_cv.pdf
```

This writes:

* `private/candidate_profile.full.json`: full profile with name and contact (git-ignored, never published)
* `config/candidate_profile.json`: sanitised profile (no name, contact, employers or city), safe to commit
* `config/search_queries.json`: generated titles, skills, experience range, LinkedIn queries and sources.
  Your manual edits to `sources`, `search_phrases`, `phrase_groups`, `min_match_score`, `locations`,
  `remote_preferences`, `excluded_job_types`, `blocked_companies`, `extra_job_titles` are kept when you regenerate.

### Run a scan locally

```bash
cp .env.example .env    # fill in values; never commit .env
set -a; source .env; set +a
python -m scripts.run_scan --force --no-notify          # data -> ./data, dashboard data -> ./dashboard/data
python -m scripts.validate_data --cv private/candidate_cv.pdf
python -m http.server -d dashboard 8000                 # open http://localhost:8000
```

## 4. GitHub repository setup

1. Create a repository (e.g. `devops-job-hunter`) and push this code to `main`.
2. **Make it public** if you want free GitHub Pages: *Settings → General → Danger Zone → Change visibility*.
   (Pages on private repos needs a paid plan.)
3. Check that `private/`, `.env` and any `*.pdf` are not in the repo: `git ls-files | grep -Ei 'pdf|private|\.env$'` must print nothing.

## 5. GitHub Actions setup

* *Settings → Actions → General → Workflow permissions*: leave the default **Read repository contents**.
  The workflow asks for `contents: write` only in the scan job (to push the `data` branch) and
  `pages: write` + `id-token: write` only in the deploy job.
* Scheduled runs start automatically after the first push. GitHub may delay or skip scheduled runs under load,
  and disables schedules in repos with no activity for 60 days (re-enable from the Actions tab).
  Each source keeps its own `last_run`, so late runs simply pick up where they left off.
* `concurrency: job-hunter` prevents overlapping scans.

## 6. GitHub Secrets

*Settings → Secrets and variables → Actions → New repository secret*

| Secret | Required | Purpose |
|---|---|---|
| `NTFY_TOPIC` | yes, for alerts | Your private ntfy topic name (treat it like a password) |
| `NTFY_SERVER` | no | Defaults to `https://ntfy.sh` |
| `NTFY_TOKEN` | no | Access token if your topic/server needs auth |
| `BRAVE_API_KEY` | for LinkedIn | Brave Search API key (https://api-dashboard.search.brave.com) |
| `SERPER_API_KEY` | alternative | Serper.dev key (used if Brave is not set) |
| `SERPAPI_API_KEY` | alternative | SerpApi key |
| `CANDIDATE_CV_B64` | no | Base64 of your CV PDF if you want the profile rebuilt on every run. Otherwise `config/candidate_profile.json` is used. |

```bash
# set secrets with the GitHub CLI
gh secret set NTFY_TOPIC --body "your-long-random-topic"
gh secret set BRAVE_API_KEY            # paste when prompted
base64 -w0 private/candidate_cv.pdf | gh secret set CANDIDATE_CV_B64   # optional
```

Without a search API key the LinkedIn source reports `unavailable` on the dashboard (it is never silently skipped);
all other sources keep working.

## 7. ntfy setup (phone notifications)

1. Install **ntfy** from the Play Store / App Store (or F-Droid).
2. Pick a long, random topic name, e.g. `djh-alerts-<16 random hex chars>`. Anyone who knows the name can read it.
3. In the app: **+ → Subscribe to topic →** enter the topic, server `https://ntfy.sh` → Subscribe.
4. Save the same name as the `NTFY_TOPIC` secret.
5. Test from your computer: `curl -d "test from job hunter" https://ntfy.sh/<your-topic>`

Each notification looks like:

```
NEW DEVOPS JOB FOUND
Job Title: Azure DevOps Engineer
Company: Example Company
Location: Remote (India)
Experience: 3–5 Years
Match Score: 92/100
Application Method: Email CV
Recruiter Email: careers@example.com
Why it matches:
Azure, Kubernetes, Terraform, CI/CD.
CV Submission Instructions:
Send your updated resume to careers@example.com.
Original Job Post:
https://example.com/job-post
```

Each alert carries a PNG "post card" (job details + the post text). It is rendered from the text, not a screenshot:
LinkedIn can't be screenshotted without logging in, and its robots.txt forbids automated fetching.
Turn it off with `notifications.attach_card_image: false`.

Tapping it opens the original post; an "Email recruiter" button opens your mail app (nothing is sent automatically).
At most 15 notifications per run (`settings.json → notifications.max_per_run`); the rest go out next run.

**Test it:** Actions → **ntfy-test** → Run workflow sends a greeting to your topic.

## 8. GitHub Pages deployment

*Settings → Pages → Build and deployment → Source: **GitHub Actions***.
Then run the workflow once (next section). Your dashboard will be at:

```
https://<your-github-username>.github.io/<repo-name>/
```

The deploy job copies `dashboard/` and the latest `site/jobs.json` from the `data` branch into the Pages artifact.
It runs after scans that changed data, on manual runs, and when you push dashboard changes.

## 9. Search configuration

`config/search_queries.json`:

| Key | Use |
|---|---|
| `target_job_titles` | Titles used for title matching (generated from your CV) |
| `linkedin_search_titles`, `phrase_groups` | Build `linkedin_queries`; 3 queries run per scan in rotation |
| `skill_keywords`, `experience_range`, `locations`, `remote_preferences` | Generated from the CV |
| `sources.<name>.enabled / min_interval_minutes` | Turn sources on/off and limit how often each is called |
| `sources.career_pages.companies` | Add companies: `{"company":"Acme","type":"greenhouse","board":"acme"}` or `{"company":"Acme","type":"html","url":"https://acme.com/careers"}` |
| `freelance_search_terms` | Build `linkedin_freelance_queries` (source `linkedin_freelance`, 2 queries every 6 h) |
| `min_match_score` | Minimum score for the main results (default 60) |
| `excluded_job_types`, `blocked_companies` | Extra filters |

### Freelance projects

Posts that say freelance, part-time, project-based, hourly, gig or short-term project are tagged
`engagement: "freelance"` (a plain "contract" role stays a job). They are kept **out of the main email-jobs
list** and shown in a separate **Freelance projects** tab, with alerts titled `NEW DEVOPS FREELANCE PROJECT`.
For freelance only, the contact may be an email printed in the post, a WhatsApp number printed in the post
(`wa.me` link), or "DM / comment" when the post asks for that. Contacts are copied from the post, never guessed.
Easy Apply, ATS-only, expired and duplicate posts are still excluded, and the same CV match threshold applies.

`config/settings.json` holds scoring weights (`matching.weights`), score caps, verification rules
(`accept_search_snippet_evidence`, `max_post_age_days`, placeholder domains), HTTP timeouts/retries and notification limits.

## 10. Run a manual scan

GitHub → **Actions → job-hunter → Run workflow**. Options: `force` (ignore per-source intervals),
`sources` (e.g. `hn_whoishiring linkedin_posts`), `notify`.

```bash
gh workflow run job-hunter.yml -f force=true
gh run watch
```

## 11. Inspect logs

* Each run's **Summary** tab shows a table of sources, postings and classifications.
* Logs are one JSON object per line: `gh run view --log | grep '"level": "ERROR"'`.
* The full scan log is uploaded as the `scan-log-<run id>` artifact (kept 7 days).
* The dashboard's **Sources and scan health** panel shows each source's last run, status and last error.
* `data/state.json` on the `data` branch keeps the last 100 run summaries.

## 12. Troubleshooting

| Symptom | Fix |
|---|---|
| `linkedin_posts: unavailable – no search API key` | Add `BRAVE_API_KEY` (or Serper/SerpApi) secret |
| Source shows `error: HTTP 429` / `AccessDenied` | The site is rate-limiting; raise its `min_interval_minutes` |
| No notifications | Check `NTFY_TOPIC` secret, that the phone is subscribed to the same topic and server, and the run summary's "Notifications" line |
| Pages 404 | Settings → Pages → Source must be **GitHub Actions**; run the workflow once |
| `push failed` in the commit step | Workflow permissions: the scan job needs `contents: write` (already in the YAML); check branch protection on `data` |
| Validation step fails | Read the `::error::` lines; the step blocks publishing if anything private or non-confirmed would go public |
| Scheduled runs stopped | GitHub disables schedules after 60 days without repo activity; re-enable in the Actions tab |

## 13. Data persistence strategy

Runners are ephemeral, so the workflow checks out the `data` branch into `./state` as a git worktree, runs the scan
against it and pushes a commit only if something changed (with retry + rebase). JSON was chosen over a SQLite file
because it is diff-able, can't be left half-written (atomic tmp+rename writes), merges cleanly and is small at this
scale. Artifacts were rejected as the primary store because they expire. Notification state (`notification.sent_at`)
lives in the same records, so a job is notified once even across runs.

## 14. Public repository security

* `private/`, `*.pdf`, `.env*` are git-ignored. The CV never enters git; in CI it is decoded from a secret into
  `$RUNNER_TEMP` (mode 600) and deleted at the end of the job.
* `config/candidate_profile.json` is sanitised (no name, phone, email, LinkedIn, employers, city).
* `scripts/validate_data.py` runs before every publish and fails the run if the candidate's name/email/phone/LinkedIn
  or any secret value appears in public data, or if a non-confirmed job would be listed.
* Secrets are only passed as env vars to the scan step; logs redact `key=`/`token=` parameters and secret values.
* Workflow inputs are passed through env vars and sanitised (no `${{ }}` interpolation inside shell).
* Only public job information is stored: no private recruiter conversations.

## Daily Gmail drafts (4 PM IST, never sent)

`.github/workflows/daily-drafts.yml` runs once a day at 10:30 UTC (16:00 IST) and puts **one Gmail draft per new
confirmed email job** (and per freelance project whose post prints an email) into your Gmail **Drafts** folder,
addressed to the recruiter email from the post, with a short cover note and your CV PDF attached. Then it sends one
ntfy alert ("N CV email drafts ready in Gmail"). **It never sends mail**: it only appends drafts over IMAP; there is
no SMTP code. You review and press Send yourself.

* Secrets: `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD` (Google account > Security > 2-Step Verification > App passwords),
  `CANDIDATE_CV_B64` (`base64 -w0 cv.pdf`; GitHub secrets hold up to 48 KB).
* Each job is drafted once (`data/drafts.json` on the data branch stores job ids and times only).
  A second run on the same day does nothing unless started with `force`. `all_jobs` drafts every listed job not drafted yet.
* LinkedIn-DM / WhatsApp-only freelance posts get no draft (there is no address to write to).
* GitHub's own schedule can be late or skipped; to get the run on time, trigger it from cron-job.org
  (`POST https://api.github.com/repos/<owner>/<repo>/actions/workflows/daily-drafts.yml/dispatches`, body `{"ref":"main"}`).

## Source notes and limitations (honest status)

| Source | Status |
|---|---|
| LinkedIn public posts | Works through a search API. LinkedIn's robots.txt disallows crawlers, so the original post page is **not** fetched; evidence is the text the search engine indexed, labelled `search_snippet`. Possibly truncated addresses go to `NEEDS_MANUAL_VERIFICATION`. Set `accept_search_snippet_evidence: false` to require full pages. Google's Custom Search JSON API is not used because Google shuts it down on 1 Jan 2027. |
| Hacker News Who is hiring | Live-tested: many posts say "email your resume to …", the best email-apply source among the public APIs. Mostly US/EU roles, so location scoring rejects many. |
| Remotive, Arbeitnow, Remote OK, Jobicy, Himalayas | Live-tested and working. Nearly all of their jobs apply through an ATS, so most are classified `EXTERNAL_ATS_ONLY` (correctly). Remotive's terms ask for ≤4 calls/day and a link back. |
| Career pages | Greenhouse/Lever/Ashby use the vendors' public board APIs; HTML pages honour robots.txt. The company list starts empty: add companies you care about. |
| LinkedIn Jobs (`/jobs/view/`) | Deliberately skipped (Easy Apply / LinkedIn-only). |
