# CLAUDE.md: web3 job scraper and BD watcher

## Who this is for

This repo belongs to Jay, a Principal Consultant at a crypto recruitment agency covering Solana and Rust engineering. Jay is not a developer.

- Explain every change in plain English: what it does and why.
- Keep changes small and work through them one step at a time (see Build order).
- Never push to `main`. Open a pull request for every change so Jay can approve it.
- Before opening a PR, run the changed scraper in dry-run mode and show Jay a sample of what it would send.

## Current phase: pause until Monday 21 Dec 2026 (Jay, 16 Dec)

Jay wants a few days of real alerts before anything else changes. Until Monday 21 Dec:

- **Only fix things that break.** No new features. One exception, asked for by Jay on 16 Dec: the morning email (build step 5, see "Morning email" below).
- **Every time Jay sends a message, first check the latest scheduled runs** of all three workflows (Web3 Job Scraper, BD Trigger Watcher and the dry run) and tell him if anything failed.
- **Keep this file up to date** with every rule agreed with Jay, so a fresh session can pick up from it.
- **Repo privacy:** Jay has a note (16 Dec) on what going private changes, the Actions minutes it costs and the Patch app fix. He decides after the pause. Change nothing until he does.

After the pause, in this order:

1. The monthly cost of the Claude step (reading the careers pages that wait for it), worked out from the real runs.
2. The job board audit report (report only, no code changes).

Jay will bring a batch of fixes from the real alerts at the same time. Already agreed for that batch:

- **Skip general applications** (Jay, 16 Dec), such as "Don't See A Perfect Fit?". They aren't real roles.
- **Skip intern and campus roles** (Jay, 16 Dec), such as "Campus Python Software Engineer (Intern)".
- **Name the careers pages that failed** (Jay, 16 Dec). The first real watcher run after #7 had 14 failed, up from 4. The log can't name them (counts only), so give Jay the list another way, for example in the Sheet.
- **Remember careers pages Jay rejected** (Jay, 16 Dec). On 16 Dec Jay checked every "needs Jay" row. Where the guess was wrong and he found no careers page, he deleted the Careers URL. At the 30-day recheck, `discover()` would suggest the same wrong page again. The fix:
  - The finder keeps the page it suggested for each row.
  - A page Jay deleted or replaced is never suggested again for that company.
  - The rows he already cleared become "no careers page", with "Jay checked, no careers page" in Evidence.
  - Job board lookups and the monthly recheck keep running, so a real page or listing that appears later is still found.
- **Mute Solana Foundation "Language Lead" roles** (Jay, 17 Dec). 17 of them were in the 16 Dec backlog.
- **Drop posts from recruitment agencies** (Jay, 17 Dec). Keep a list of agencies Jay can add to himself, for example a Sheet tab, so it needs no PR. Gazelle Global looks like one. Check it is an agency before adding it.
- **The Ashby board `rain` is Rain (rain.xyz)** (Jay, 17 Dec). The same role came through twice, once named "Rain.fi", which is a different company (part of Jupiter). Name that board Rain, so the copies merge under the right company.
- **Add Jay's January plan companies to the Targets tab** (Jay, 17 Dec). They are on his Org maps Sheet. One of them came through as NEW on 16 Dec.
- **A tag from the loose name match says "check"** (Jay, 17 Dec). A company was tagged as a past client because its short name matched a longer name on the Clients tab, like "X" against "X Protocol". A tag that comes only from the looser match (which drops words like Protocol and Labs) is marked "check" until Jay confirms it, for example by adding the exact name to the Clients tab.
- **Rust-only roles outside Solana go in their own section at the bottom of Jay's digest** (Jay, 17 Dec). These are roles that match on Rust only, with no Solana or Anchor mention, at companies outside the Solana ecosystem, such as Coinbase, Circle, Ripple and Chainalysis.
- **Clean up the market map (`jay_personal`)** (Jay asked on 17 Dec, so this is allowed). It should no longer show:
  - Engineering and design roles, such as a DevOps role at Phantom and a designer role at Mysten.
  - Talent network posts, such as "Connect with a16z crypto talent team".
  - Titles with the whole ad pasted in, as seen in a Symmetry role. Fix the title instead.
  - Roles with no company name. Fill the name in from the original ad, or drop the role.

Also agreed for after the pause (new features, Jay 17 Dec):

- **A "Market map" tab in the Sheet.** Append each market map role as a row: company, role, location, link, date first seen.
- **Flag in-house recruiter and Head of People hires** at Jay's clients and targets in his Solana feed. They are a BD signal, so show them even when the ad doesn't mention Solana or Rust (confirm this with Jay when building).

## What's in this repo

| Path | What it does |
|---|---|
| `web3_job_scraper.py` | Daily job scraper, run by `.github/workflows/scraper.yml`. Builds a Telegram digest per profile: `jay` (Solana/Rust), `hugo` (Rust, crypto-wide) and `jay_personal` (market map). |
| `bd-watcher/` | Finds each target company's careers page (`discovery.py`), then checks it twice a day and alerts on new roles that match Jay's rule (`watch.py`, `readers.py`). Run by `.github/workflows/bd-watcher.yml`. How it works: `bd-watcher/README.md`. |
| `send_telegram.py`, `send_email.py` | Send the feed's digests to Telegram. Everything that reaches Jay's own chats (never Hugo's) is also copied, and the last step of each workflow emails the copies to Jay. |
| `run_guard.py` | Makes the feed run once a day: the 06:43 morning run, or the late backup schedule if the morning run failed (see "Morning email"). |
| `sheet.py`, `company_names.py` | The Google Sheet (Targets, Clients, Memory, Test run and About tabs) and how company names are matched. |
| `.github/workflows/scraper-dry-run.yml` | Runs on every push to a branch: offline tests, a dry run of the feed and the board audit. Sends and saves nothing. |
| `tests/` | Offline tests. Made-up company names only. |
| `raises_scraper.py` | Funding raises scraper. It is no longer scheduled because it was removed from `scraper.yml` on 13 Apr 2026. |
| `tools/discover_patch_company_boards.py` | Helper for finding which job board each company uses. |
| `seen_jobs_*.json`, `jobs_digest_*.txt` | Dedupe state and digests per profile. Some belong to other team members. Don't delete them. |

Jay's own web app (the "Patch app") reads `jobs_digest.txt` through its raw GitHub URL. Don't rename or move that file without telling Jay, and flag that this link breaks if the repo goes private.

## Known problems (found Dec 2026)

Status on 16 Dec 2026: 1 to 7 are fixed (PRs #1 to #7). 8 and 9 are open (build order steps 4 and 6). Newer known issues are listed after them.

1. **Wrong boards.** In the `CRYPTO_COMPANIES_*` lists:
   - "Render Network" points at Ashby `render`, which is almost certainly Render the cloud host.
   - "Zeta Markets" points at Lever `zeta`, which is Zeta the Indian fintech (zeta.tech).
   - "Sonic SVM" points at Greenhouse `sonic`, which posts roles like "Plant Closeout Specialist".

   All three are also in `SOLANA_ECOSYSTEM_COMPANIES`, so every role on those boards gets through. Check every board mapping, not just these three.
2. **Allowlist shortcut.** `_matches_jay` passes any role at a `SOLANA_ECOSYSTEM_COMPANIES` company without reading the ad.
3. **Title-only matching for most sources.** `_description_for` only fetches descriptions for Greenhouse, Lever and Ashby URLs. Aggregators, Getro boards (including jobs.solana.com) and LinkedIn are judged on the title alone.
4. **Getro reader only sees the first batch.** `_getro` only parses the jobs in the first page of HTML.
5. **Company names in the keyword check.** The match runs against company names too, so "Anchor Co-Living" matched `anchor`.
6. **Duplicates and missing companies.** The same role arrives from several sources (for example web3.career and defi-jobs.xyz), and some posts have no company name.
7. **bd-watcher has never watched anything.** All ~150 entries in `companies.yaml` still have `ats: null` because discovery never filled them in, and `state.json` hasn't changed since 10 Jul 2026. "Sanctum" is listed twice.
8. **raises_scraper.py reads news headlines**, so it posts market news like lawsuits and fund flows instead of funding rounds.
9. **The repo is public.** Secrets are correctly stored as GitHub Actions secrets, but the target lists and feeds are visible to anyone.

Newer, still open (16 Dec 2026):

- **7 of the 22 Getro job boards can't be read by the finder** from GitHub. Two are down for the daily feed too: jobs.safary.club answers 404, and jobs.delphiventures.io no longer resolves (the Delphi test case below depends on it). The others are read by the feed's older page reader but don't give the finder their company list. Rows with no match are tried again each run without a message. For the job board audit.
- **Scheduled runs start late,** often by hours (a 15:30 UTC watcher run has started at 02:30 the next day, and the 08:00 UTC feed anywhere from 16:00 that day to 04:00 the next). Since 16 Dec the morning runs are started by a scheduled task instead (see "Morning email"). The afternoon watcher run is still a GitHub schedule.
- **36 watched companies wait for the Claude step,** which is counted but not switched on. See the current phase.
- **The Proposals tab** (step 3) isn't built yet.

## Rules for Jay's job feed (profile `jay`)

Show a role if its title **or full description**:

- mentions **Solana**, and the company or role is crypto, web3, blockchain or digital assets, **or**
- mentions **Rust** as a whole word (so "trust" doesn't count), and the company or role is crypto, web3, blockchain or digital assets.

Further rules:

- **Any role type counts:** engineering, CTO, marketing, ops, legal and so on.
- **Read the full description for every source.** Follow aggregator and Getro links through to the original ad (usually on the company's ATS) and fetch the description from there. Fill in missing company names from the original ad.
- **De-duplicate** by company plus normalised title.
- **Tag every role** as one of:
  - **CLIENT**: a Plexus client. Still shown.
  - **TARGET**: on the target list.
  - **NEW**: on neither list.
- **Hide roles posted more than 3 months (90 days) ago.** Use the earliest posting date of any copy. Roles with no known date are shown. A hidden role is remembered as seen, so it is never sent later. (Jay, 15 Dec 2026.)
- **Send each role once.** After that, only new roles, daily.
- **Flag "struggling to hire"** on roles open 2 to 3 months, and on reposts. A repost (the company takes the ad down and posts it again 2+ weeks later) is the one case where a role is sent again, once, flagged as reposted, even if it was first posted more than 3 months ago.
- **Overlap with Hugo's Rust feed is expected and fine.** Don't change the `hugo` or `jay_personal` profiles unless Jay asks. The 3-month rule is for Jay's feed only.

**Anchor** only counts as the Solana framework. That means phrases like "Anchor framework", `anchor-lang`, "Rust/Anchor", "Anchor (Solana)", or "Anchor" in the same sentence as Solana or Rust. Never match company names (Anchorage Digital, Anchor Co-Living, Anchor Protocol) or ordinary English ("anchor the team").

### Test cases (from Jay's Telegram digest, 25 Nov to 13 Dec 2026)

These predate the 3-month rule. A "must stay" role posted more than 3 months ago is now hidden, and the dry-run report says so.

**Must disappear:**
- Every role from Ashby `render`: Paid Media Manager, Software Engineer Cloud Infrastructure, Technical Recruiter, Software Engineer Build Performance, Staff Product Analyst, Senior Brand Designer, Senior Director of Engineering Runtime.
- Every role from Lever `zeta`: Senior Manager Legal, Sr. Associate Data Privacy, Technical Support Engineer I/II, Senior Director Product and Solutions Engineering.
- Every role from Greenhouse `sonic`: Plant Closeout Specialist, LMS Administrator, Training and Organizational Development Manager.
- Anchor Co-Living, Live-In Care Coordinator.

**Must stay:**
- Helius Senior Rust Engineer, Privacy. Show it once, with the web3.career and defi-jobs.xyz copies merged into it.
- Helius Senior and Staff Backend Engineer, Data Platform.
- Blockchain Engineer from the Solana listing on the Delphi board.
- Zama Solana Program Engineer. Show it once, with the cryptojobslist and web3.career copies merged.
- "Solana Developer, Within European timezone", with its company name filled in.

**Keep only if the full description mentions Solana or Rust:**
- Phantom Creative Operations Manager and Junior Brand Designer
- Helius People Ops Generalist
- Privy Infrastructure Engineer and Social & Content Marketing
- Turnkey Account Executive
- Ondo Senior Backend Engineer
- the Solana Data Scientist listing

## Growing the target list

- **Who gets proposed:** only companies with at least one ad that mentions **Solana or Anchor** (the framework). Rust-only companies still appear in the feed but are never proposed.
- **Approval:** proposals go into a weekly list for Jay. Companies he approves join the target list, and discovery runs automatically so the watcher starts tracking their careers board.
- **Sources for proposals:**
  - NEW companies from the job feed
  - Solana raises
  - the VC and ecosystem job boards already scraped
  - later, a weekly search of Ashby, Greenhouse and Lever job pages for Solana roles, using the Claude API web search tool

## Clients

The Plexus client list records each client as active or lapsed. It lives on the Sheet's **Clients** tab, one row per client, with a Status of `current`, `mine` (Jay's own), `past`, `lapsed` or `closed`. Jay changes a client's tag by changing its Status cell. A blank or unrecognised Status counts as current.

- **Active client:** tag its roles CLIENT and add "check owner before contacting".
- **Lapsed client:** treat it as a normal BD target.
- **Closed client** (Jay, 15 Dec 2026): the company has shut down. Still tagged PAST CLIENT. Never watched (its Targets row is set to "off"), never added back to the watch list, and never picked as a name-drop in outreach written for Jay.
- **Candidates currently at a client:** show them with a "tread carefully" flag.

Never exclude anyone automatically.

**Which clients the BD watcher watches** (Jay, 15 Dec 2026):

- Every current client, Jay's own and colleagues', plus lapsed clients (they count as targets) and the clients that were on the old watcher list.
- Past clients are not all watched. A past client joins the watch list automatically the first time one of its roles reaches Jay's Solana/Rust feed.
- Clients sit on the Sheet's Targets tab with a client Source, so they never get a TARGET tag in the feed.
- The watcher checks every new role with the same Solana or Rust rule as Jay's feed, reading the full ad, so big clients only alert on roles that match. Each alert carries its CLIENT, MY CLIENT, PAST CLIENT or TARGET tag.
- An ad the watcher can't read is tried on three runs. After that, a role at a MY CLIENT, PAST CLIENT or TARGET company is sent once, marked "Couldn't read the ad, check by hand", with its title and link. A CLIENT (colleague's) role is dropped.

**Job boards as a careers source** (Jay, 15 and 16 Dec 2026):

- Rows with no careers page, no website, a bot check or "needs Jay" are looked up on the job boards the feed already reads, jobs.solana.com first. A listing with open roles becomes the careers source.
- Same website means high confidence. Same exact name alone means "check": watched, its alerts say so, and Jay confirms it, because two companies can share a name.
- A missing website is filled in from jobs.solana.com when a company there has exactly the same name (also "check").
- "Needs Jay" rows: Evidence starts with the reason, so Jay can sort by it, and the Careers URL holds the best guess. Each one is listed in Jay's Telegram summary once, on the run that sorts it, not on every run. A page Jay pastes into a "needs Jay" row only counts once he sets Confidence to "confirmed by Jay". Until then the finder ignores it and could replace it at the recheck.
- A listing whose ads all point to one job board with a public feed (Ashby, Greenhouse and so on) is read there. Otherwise the job board's page for that company is read. Watched companies whose own page waits for the Claude step, or whose ads sit on another job board, move to the board's listing. Pages Jay confirmed never move.
- When an ad sits on the company's own site, the Solana or Rust check reads the job board's copy first, then the company's page. Alerts link to the company's own ad.
- When a company's careers page changes, the watcher reads it silently once, like a first read, so its open roles aren't sent again as new.
- The same silent read happens when a company read in the last week comes back with none of the roles it had (3 or more on both reads), because its roles got new ids. (16 Dec: companies watched before the page was remembered moved to a job board, and old roles at three of them were sent as new.)
- A careers page Jay confirmed that has gone is reported to him once, not on every run. He hears again only for a different page, or if it comes back and goes again.
- Boards that couldn't be read never send a summary on their own.

**Company names in the Sheet** (16 Dec 2026):

- Rows are matched by exact name first, the same way as the CLIENT and TARGET tags. "X Labs" and "X Foundation" are two companies with their own rows. The looser match (which drops words like Labs, Foundation and Protocol) is only the fallback. Before 16 Dec the loose match came first, so a pair could share one row. Such a row is looked at again once.
- A company typed into the Targets tab twice is looked at once, from the first row. The copy gets "Listed twice" in Evidence and is named once in Jay's summary so he can delete it.

**Sector** (Jay, 15 Dec 2026): the Clients and Targets tabs have a Sector column, which is Jay's. It was filled once from his `Company_Sectors.csv`, imported into the Sheet as a tab, by exact name only. No match stays blank for Jay to fill. Never commit that file, and never write to the column again.

## Morning email (Jay, 16 Dec 2026)

Jay wants everything in his inbox by 8:30 UK time so he can use it for the day.

- **The morning runs start at 06:43 UK time.** A Claude scheduled task ("Morning runs for Jay's email") starts the feed and the watcher through GitHub's "run workflow" button, because GitHub's own schedules start hours late. The feed takes about 20 minutes and the watcher about 8, so the emails arrive around 07:05 to 07:15.
- **The feed runs once a day** (fixed 17 Dec). A feed day starts at 06:00 UK time. `run_guard.py` skips a run when the feed already finished successfully since then. So the 06:43 morning run always runs, and the old 08:00 UTC schedule, which starts 8 to 20 hours late, is only a backup that runs on a day the morning run failed. (The first rule, "not in the last 20 hours", let the late backup run every evening and would have skipped every morning run.) This also keeps the Patch app's `jobs_digest.txt` from being replaced by a near-empty second digest. A run started by hand with "force" ticked always runs.
- **The watcher's morning schedule (06:30 UTC) was removed**, because the 06:43 task replaces it. Its 15:30 UTC schedule stays for the afternoon run.
- **One email per run, a copy of Jay's Telegram.** Everything sent to Jay's own chats (his feed, the market map, and the watcher's alerts and summaries) is copied, never Hugo's. Backlog files come as attachments. A run that sends Jay nothing sends no email. Subjects are "Job feed, Thu 17 Dec 07:05" and "BD watcher, Thu 17 Dec 06:52". Telegram keeps working as before.
- Sent from Jay's Gmail with an app password, to his work address. Until the three secrets are set, the email step does nothing and the run still passes. A failed send turns the run red, and the log names only the type of error.
- Test runs never email.

## Data and safety

- While the repo is public, never commit the client list, target list or any personal data. Read them from the Google Sheet using credentials held in secrets.
- **The Sheet is the master copy** (Jay, 15 Dec 2026). Jay edits clients and targets there. The `PLEXUS_CLIENTS` and `PLEXUS_TARGETS` secrets are only a backup: they fill an empty tab once, and they are used for tags only when the Sheet can't be read, in which case Jay's digest says so. Never re-add from the secrets anything Jay has deleted in the Sheet.
- No logged-in LinkedIn scraping. Don't bypass CAPTCHAs or bot checks. Flag those sites for Jay to check by hand.
- This repo sends alerts only. Nothing here sends outreach to candidates or clients.
- Keep request delays, timeouts and the failure-ratio warnings.
- Any text written for Jay (alerts, emails) is plain English with no em dashes and no semicolons.
- Tags (CLIENT, MY CLIENT, PAST CLIENT, TARGET, NEW) appear only in Telegram, Jay's email and the Sheet, never in committed files. Logs show counts only, never company names or email addresses.
- Tests use made-up company names only. Before opening a PR, scan its diff and text for real names from Jay's lists.
- Test runs send nothing and commit nothing. The BD watcher's test run (dry_run) writes what it would have sent to the Sheet's Test run tab. Its finder step still writes what it finds to the Targets tab, as it always has.
- Never start two BD watcher runs at once, because both would write the Sheet. Since 16 Dec the workflow makes a second run wait for the first (a concurrency group), but still check before starting a test run.
- Google Sheets allows 60 writes a minute. Write each row's changes in one request. The Sheet client waits and retries when Google says slow down.

## Build order

Status on 16 Dec 2026: steps 1 and 2 are done, except the Claude step in step 2 (counted, not switched on). Step 3 has its Targets and Clients tabs, not the Proposals tab. Steps 4 to 6 haven't started.

1. **Fix Jay's job feed** (problems 1 to 6). Pass the test cases above.
2. **Get bd-watcher working.**
   - Run discovery.
   - Merge its company list with Jay's target list into one list. Jay will upload the target list in the session. Don't commit it.
   - Add a reader for custom careers pages. For example, careers.r3.com runs on Teamtailor. Use Playwright to load the page, then the Claude API to extract each job's title, link and description. Only do this when the page has changed since the last check.
3. **Proposed companies.** Set up a Google Sheet, reached through a Google service account, with three tabs:
   - Targets
   - Clients, with an active/lapsed status
   - Proposals, with an Approve column
4. **Raises.**
   - Put the scraper back on a schedule.
   - Switch from news headlines to funding-round data. The RootData endpoint already in `raises_scraper.py` is a start, and DefiLlama raises include a chains field.
   - Keep only Solana-related rounds from seed to Series B. Ignore market news.
5. **Email alerts.** Send the same "act today" alerts as Telegram, from Jay's Google account using a Gmail app password, to his work Outlook address. Built on 16 Dec (see "Morning email"). It sends once Jay has added the three Gmail secrets.
6. **Repo privacy.** If Jay makes the repo private, update how the Patch app fetches the digest.

## Secrets (GitHub Actions)

**Already set:** `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_CHAT_ID_HUGO`, `TELEGRAM_CHAT_ID_JAY_PERSONAL`, `GOOGLE_SERVICE_ACCOUNT_JSON`, `SHEET_ID`, and the backup lists `PLEXUS_CLIENTS` and `PLEXUS_TARGETS`.

**To add when needed:**
- Step 2, the Claude step: `ANTHROPIC_API_KEY`
- Step 5, the morning email (asked for on 16 Dec): `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD` (a Google app password, which needs 2-step verification on) and `ALERT_EMAIL_TO` (his work address, or several separated by commas)

Ask Jay to add each secret himself in Settings, then Secrets and variables, then Actions. Never ask for secret values in chat.
