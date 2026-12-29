# CLAUDE.md: web3 job scraper and BD watcher

## Who this is for

This repo belongs to Jay, a Principal Consultant at a crypto recruitment agency covering Solana and Rust engineering. Jay is not a developer.

- Explain every change in plain English: what it does and why.
- Keep changes small and work through them one step at a time (see Build order).
- Never push to `main`. Open a pull request for every change so Jay can approve it.
- Before opening a PR, run the changed scraper in dry-run mode and show Jay a sample of what it would send.

## Current work (Jay, 22 and 23 Dec 2026)

The pause ended on 21 Dec. Standing rules:

- **Every time Jay sends a message, first check the latest scheduled runs** of all three workflows (Web3 Job Scraper, BD Trigger Watcher and the dry run) and tell him if anything failed.
- **Keep this file up to date** with every rule agreed with Jay, so a fresh session can pick up from it.
- **Repo privacy:** Jay chose to leave the repo public for now, and accepts that the committed digests are public. Change nothing until he decides otherwise.

Jay's 22 Dec fixes, in this order:

1. **PR A (his items 1 to 5): merged 22 Dec (#12).** The company comes from the job, pages that aren't jobs are skipped, the Blocked tab, one copy per role, and the finder's wording. The rules are in the sections below.
2. **PR B (his items 6 to 8): the Patch split**, agreed on 17 Dec. Merged 23 Dec (#13). The first run under it is the 06:43 run on 24 Dec, which sends the one-time catch-up file. It replaces the 17 Dec idea of a Rust-only section at the bottom of Jay's digest. The rules are in "Rules for Jay's job feed" and "Hugo's job feed" below.
   - **Patch column** on the Targets and Clients tabs, Jay or Hugo. Jay if the company has a board on jobs.solana.com, a Solana program, or Solana, SVM or Anchor in its recent ads, otherwise Hugo. "check" with a note in Evidence when unsure. A value Jay types always wins.
   - **January plan:** Jay pastes his list into a "Plan" tab (company, also known as, website, Patch). Each one goes on the Targets tab with that Patch, or has its Patch set on the Clients tab if it's already a client. Never commit the list.
   - **Jay's feed:** a role comes to him if (a) the title or ad mentions Solana, SVM or Anchor (the framework), at any company, or (b) the company's Patch is Jay, or (c) the company is on jobs.solana.com and isn't marked Hugo. Engineering roles first, everything else at the bottom under "Other roles at Solana companies". Tags, struggling flags and send-once stay.
   - **No 3-month limit at Jay's Solana companies** (Jay, 22 Dec): roles that reach him by (b) or (c) show "open since Apr 2024 (32 months)" instead. Roles that only reach him by (a) keep the 3-month rule. One catch-up attachment, sent once: every role still open at his Solana companies, open over 3 months, that he wasn't sent in the last four weeks. The replay reports the count first.
   - **Hugo's feed:** his Rust rules, minus anything that goes to Jay, plus the Rust roles that used to come only to Jay. CLIENT, PAST CLIENT and TARGET tags in his Telegram only (never in committed files or logs), with Jay's own clients shown as JAY'S CLIENT. Engineering roles first.
   - **A tag from the loose name match says "check"** (Jay, 17 Dec), in every feed. A company was tagged as a past client because its short name matched a longer name on the Clients tab, like "X" against "X Protocol". A tag that comes only from the looser match (which drops words like Protocol and Labs) says "check" until Jay confirms it by adding the exact name to the Clients tab.
   - **Nomic Foundation** shows "CLIENT (check)" in Hugo's feed until Jay adds "Nomic Foundation" as its own row on the Clients tab.
   - **Watcher:** only Patch = Jay companies. No watcher for Hugo yet.
   - **Before merging:** a dry run against the 16 Dec backlog that says how many roles stay with Jay, move to Hugo and drop, and lists every company marked Jay or "check" for him to review.
   - **Decided while building (22 Dec):**
     - A blank Patch cell is watched until the fill step writes one.
     - **Check rows are watched too, for Solana roles only** (22 Dec). The first fill marked 137 of 250 Targets rows "check", mostly because none of their ads could be read. Leaving them out would have cut the watcher from 209 companies to about 91. A check or blank row only alerts on roles whose ad mentions Solana, SVM or Anchor, so nothing of Hugo's reaches Jay. Only Hugo rows aren't watched. Confirm this with Jay.
     - The fill step runs after the watcher on every watcher run, test runs included (like the finder, it writes the Sheet). It only fills blank cells, and an automatic "check" is looked at again after a week. Its log prints counts only.
     - The watcher follows the feed's rule, so every new role at a Patch = Jay company alerts, not only Solana or Rust ones. Confirm this with Jay after the first week.
     - The catch-up waits for a day the Sheet can be read, so it isn't wasted on a day the Patch column is unknown.
     - The feed version went to 3, so on the first run a big batch for Jay or Hugo goes as one file (the existing backlog step).
     - Hugo's catch-up: on that first run, roles Jay was sent under the old rule that Hugo never had get their ad read once (up to 400) and go to Hugo if it mentions Rust, not Solana, at a crypto company.
     - The replay is the feed's test run started by hand with "with_sheet" ticked. It reads the Sheet, never writes it, prints counts only and uploads nothing. The review list (every company marked Jay or check, check rows first) goes to the Test run tab on a watcher test run.

Jay's 23 Dec decisions (before his Christmas break):

- **Catch-up check:** 8 of the 9 roles Jay named that only reached Hugo on 16 Dec go in the 24 Dec catch-up file. The ninth (posted 25 Nov) was sent to Jay on 25 Nov and is under 3 months old, so send-once keeps it out. Checked by running the selection code against that day's jobs.solana.com listings.
- **Pause the 06:43 morning task until 4 January** once the 24 Dec run checks out. GitHub's own schedules (the late feed backup and the 15:30 UTC watcher) are enough while he's off. Switch it back on for 4 January.
- **Email stays off** for now (the three Gmail secrets aren't set).
- **The unread companies, by name** (item 3 below, built 23 Dec): the watcher writes every watched company it couldn't read, and why, to a "Not read" tab on the Sheet, rewritten on every run. A test run writes the same list to the Test run tab instead. Names never go in the log.

Jay's 28 Dec decisions (to be ready before 4 Jan):

- **All PRs ready to merge by the end of Wed 30 Dec**, so there are clean runs before the 4th. The dead boards and the two job sites went into one feed PR (they share the catch-up file). The Claude step is its own PR and can wait until after the 4th if it isn't ready.
- **Dead job boards:** the board audit (`tools/audit_boards.py`) sorts the boards with no jobs into three groups: (1) wrong or moved name, (2) no longer hiring there (no such board and no other board found), (3) working but no open roles. Only group 1 is fixed, and only when the new board links back to the company's own website: the website the Getro job boards list for the company, or, when they list none, a website that carries its name. A board with no website, or another company's, is listed for Jay to check by hand and not used. Result on 29 Dec, across every Getro job board: 11 boards fixed in all (8 moved to their new board, and 3 dead copies of a board already read removed), 3 left for Jay to check by hand because the new board shows no website, 44 no longer hiring there, and 16 working with no open roles (kept). Groups 2 and 3 are left as they are.
- **defi-jobs.xyz now redirects to clawjobs.cc** (Dec 2026). The feed reads clawjobs.cc's crypto page data, which gives each role's company, original ad and date (source "ClawJobs"). Roles sent under the old defi-jobs.xyz links still count as seen. Its crypto page lists crypto and stablecoin companies only, so it is a trusted crypto source like jobs.solana.com: its roles are no longer dropped on their title (only 12 of 46 got through) and are judged on the full ad by each feed's rule. This also lets a few more of its roles reach the market map. **myweb3jobs** ads are read from their description block, and the company comes from the page title.
- **One catch-up file for roles already open on the new sources** (the fixed boards and the two sites), not a flood and not skipped silently. It goes once, on the first feed run that can read the Sheet, with the usual Patch split: Solana to Jay, other Rust to Hugo, each in their own file. 3 months old at most: older roles are counted in the file's first line and remembered as seen. Roles first posted in the last 2 days go in the daily message as normal. On a day the Sheet can't be read they wait, unsent and not marked seen. `sources_catch_up_version` in `feed_state.json` records that it went.
- **One copy per role in Hugo's feed too** (28 Dec): copies of a role from several sites are joined as in Jay's feed (`dedupe_jay_jobs`), so a copy with no company name joins the named one. Every copy's id is remembered as seen.
- **The Claude step** (PR 3): read a page only when it changed (or has never been read), and stop for the month once it has spent $10. Jay adds the key himself.
- **The 4 Jan holiday file** (`tools/holiday_file.py`): every role Jay's own feed sent him from 25 Dec, one line each with company, role, link, date first posted, Patch value and day sent. The market map is left out. The first feed run on or after 4 Jan that can read the Sheet sends it to his Telegram as a file. It is never saved in the repo, and the log prints counts only. Catch-up and backlog files are in his Telegram only.
- **06:43 on 4 Jan:** a reminder on the evening of Sun 3 Jan switches the morning task back on, so it fires at 06:43 on the 4th by itself. A second reminder at 08:00 UK on the 4th checks the runs and the holiday file.

Then, in this order:

1. The monthly cost of the Claude step (reading the careers pages that wait for it), worked out from the real runs.
2. The job board audit report (report only, no code changes).
3. **Name the careers pages that failed** (Jay, 16 Dec). The first real watcher run after #7 had 14 failed, up from 4. The log can't name them (counts only), so give Jay the list another way, for example in the Sheet. Built on 23 Dec as the Not read tab (see above).
4. **Clean up the market map (`jay_personal`)** (Jay asked on 17 Dec, so this is allowed). It should no longer show:
   - Engineering and design roles, such as DevOps and designer roles.
   - Talent network posts (general applications are now skipped for every feed, see "One role, once").
   - Titles with the whole ad pasted in, as seen in a Symmetry role. Fix the title instead.
   - Roles with no company name. Fill the name in from the original ad, or drop the role.
5. **A "Market map" tab in the Sheet** (Jay, 17 Dec). Append each market map role as a row: company, role, location, link, date first seen.
6. **Flag in-house recruiter and Head of People hires** (Jay, 17 Dec) at Jay's clients and targets in his Solana feed. They are a BD signal, so show them even when the ad doesn't mention Solana or Rust (confirm this with Jay when building).

## What's in this repo

| Path | What it does |
|---|---|
| `web3_job_scraper.py` | Daily job scraper, run by `.github/workflows/scraper.yml`. Builds a Telegram digest per profile: `jay` (Solana/Rust), `hugo` (Rust, crypto-wide) and `jay_personal` (market map). |
| `bd-watcher/` | Finds each target company's careers page (`discovery.py`), then checks it twice a day and alerts on new roles that match Jay's rule (`watch.py`, `readers.py`). Run by `.github/workflows/bd-watcher.yml`. How it works: `bd-watcher/README.md`. |
| `send_telegram.py`, `send_email.py` | Send the feed's digests to Telegram. Everything that reaches Jay's own chats (never Hugo's) is also copied, and the last step of each workflow emails the copies to Jay. |
| `run_guard.py` | Makes the feed run once a day: the 06:43 morning run, or the late backup schedule if the morning run failed (see "Morning email"). |
| `patches.py`, `bd-watcher/fill_patch.py` | The Patch column (Jay or Hugo) and the Plan tab. The fill step runs after the watcher and only fills blank cells. |
| `sheet.py`, `company_names.py` | The Google Sheet (Targets, Clients, Blocked, Watcher memory, Test run, Not read and About tabs) and how company names are matched. |
| `.github/workflows/scraper-dry-run.yml` | Runs on every push to a branch: offline tests, a dry run of the feed and the board audit. Sends and saves nothing. |
| `tests/` | Offline tests. Made-up company names only. |
| `raises_scraper.py` | Funding raises scraper. It is no longer scheduled because it was removed from `scraper.yml` on 13 Apr 2026. |
| `tools/discover_patch_company_boards.py` | Helper for finding which job board each company uses. |
| `tools/audit_boards.py` | The board audit, run by the dry run: wrong boards, boards with no jobs in Jay's three groups, and new boards checked against the company's website. |
| `tools/holiday_file.py` | Jay's 4 Jan holiday file, sent once to his Telegram by the feed run. |
| `seen_jobs_*.json`, `jobs_digest_*.txt` | Dedupe state and digests per profile. Some belong to other team members. Don't delete them. |

Jay's own web app (the "Patch app") reads `jobs_digest.txt` through its raw GitHub URL. Don't rename or move that file without telling Jay, and flag that this link breaks if the repo goes private.

## Known problems (found Dec 2026)

Status on 22 Dec 2026: 1 to 7 are fixed (PRs #1 to #7). 8 and 9 are open (build order steps 4 and 6). Newer known issues are listed after them.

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
- **53 watched companies wait for the Claude step** (21 Dec), which is counted but not switched on. See "Current work".
- **The watcher reads about two thirds of the watched companies** on each run (139 to 141 of 208 to 209 on 19 to 21 Dec). The rest fail, are blocked or gone, or wait for the Claude step.
- **More than half of the feed's full-ad reads fail** (95 of 159, 73 of 101 and 96 of 128 on 19 to 21 Dec). For the job board audit.
- **The Proposals tab** (step 3) isn't built yet.

## Rules for Jay's job feed (profile `jay`)

**The Patch split** (Jay, 17 and 22 Dec 2026): "I keep Solana, Hugo gets non-Solana Rust." Every company on the Targets and Clients tabs has a Patch: Jay, Hugo or check (see "Current work"). A role comes to Jay by one of three routes:

- **(a)** its title **or full description** mentions **Solana**, **SVM** (not in a machine learning sentence, where it means a support vector machine) or **Anchor** (the framework), and the company or role is crypto, web3, blockchain or digital assets, **or**
- **(b)** its company's Patch is **Jay**, **or**
- **(c)** its company has roles on **jobs.solana.com** today and isn't marked Hugo.

A role that only mentions **Rust** goes to Hugo, unless (b) or (c) brings it to Jay. On a day the Sheet can't be read the Patch is unknown, only (a) and (c) apply, and Jay's digest says so.

Further rules:

- **Any role type counts:** engineering, CTO, marketing, ops, legal and so on. Under (b) and (c) no ad needs to mention anything.
- **Engineering roles first.** Everything else goes at the bottom under "Other roles at Solana companies". Only the section headings change, so the Patch app still reads `jobs_digest.txt`.
- **Read the full description for every source.** Follow aggregator and Getro links through to the original ad (usually on the company's ATS) and fetch the description from there. Fill in missing company names from the original ad.
- **De-duplicate** by company plus normalised title, then join copies that point to the same original ad (see "One role, once").
- **Tag every role** as one of:
  - **CLIENT**: a Plexus client. Still shown.
  - **TARGET**: on the target list.
  - **NEW**: on neither list.
- **Hide roles posted more than 3 months (90 days) ago**, for route (a) only. Use the earliest posting date of any copy. Roles with no known date are shown. A hidden role is remembered as seen, so it is never sent later. (Jay, 15 Dec 2026.)
- **No 3-month limit at Jay's Solana companies** (Jay, 22 Dec 2026): roles that come by (b) or (c) show "open since Apr 2024 (32 months)" instead.
- **One catch-up attachment, sent once** (`jay_catch_up.txt`): every role still open at Jay's Solana companies, open over 3 months, that he wasn't sent in the last four weeks. "Sent" means seen in the last four weeks while under 3 months old (or before the 3-month rule began on 15 Dec). `feed_state.json` records that it went. On that first run, roles at his Solana companies that were turned down before are looked at again.
- **Send each role once.** After that, only new roles, daily.
- **Flag "struggling to hire"** on roles open 2 to 3 months, and on reposts. A repost (the company takes the ad down and posts it again 2+ weeks later) is the one case where a role is sent again, once, flagged as reposted, even if it was first posted more than 3 months ago.
- Don't change the `jay_personal` profile unless Jay asks. The 3-month rule is for Jay's feed only.

## Hugo's job feed (profile `hugo`, Jay, 17 and 22 Dec 2026)

- **His Rust rule** (Rust as a whole word in the title, or in the ad on a company job board), **plus** Rust roles Jay's feed found by reading the full ad, **minus** every role that is Jay's: a role Jay's feed took this run, one Jay was sent since the split began (`patch_split_from` in `feed_state.json`), one at a company that is Jay's by (b) or (c), and one whose title or ad already read mentions Solana, SVM or Anchor.
- **Engineering roles first**, the rest under "Other roles".
- **Tags in his Telegram only**: CLIENT, PAST CLIENT and TARGET, with Jay's own clients shown as JAY'S CLIENT, and no NEW tag. His chat is never copied to email, and the committed digests carry no tags.

**Anchor** only counts as the Solana framework. That means phrases like "Anchor framework", `anchor-lang`, "Rust/Anchor", "Anchor (Solana)", or "Anchor" in the same sentence as Solana or Rust. Never match company names (Anchorage Digital, Anchor Co-Living, Anchor Protocol) or ordinary English ("anchor the team").

### Test cases (from Jay's Telegram digest, 25 Nov to 13 Dec 2026)

These predate the 3-month rule and the Patch split. A "must stay" role posted more than 3 months ago is now hidden, unless its company is one of Jay's (route b or c), and the dry-run report says so. Since the split, a "keep only if" role at one of Jay's Solana companies stays whatever its ad says, and one elsewhere stays only if the ad mentions Solana, SVM or Anchor (Rust alone goes to Hugo).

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

## One role, once, under the right company (Jay, 22 Dec 2026)

These apply to every feed (`jay`, `hugo`, `jay_personal`) and the BD watcher.

- **The company comes from the job itself,** never from the board or page it was found on. A job board sometimes files roles under the wrong company. One VC job board has an entry called "Solana" holding several Solana companies' roles. When an entry holds roles whose apply links name two or more other companies, or an apply link is a company's page on another job board, each role takes the company in its apply link (a Getro company page, or an Ashby, Greenhouse or Lever board). A role in such an entry whose link names no company gets a guess from the link's website, or no company.
- Old seen ids made with the wrong name still count, so a role isn't sent again because its name was fixed. The same goes for a renamed board (`FORMER_NAMES` in the feed's code).
- **Glued names:** the Ethereum Job Board puts the company first in some links, so "X Senior Rust Engineer" was taken as the company. The title's words come off either end of the link, and as a safety net a company name ending with the role's title loses it.
- **Counters in names:** cryptojobslist adds a number to repeated links ("...-at-x-1"), which made names like "X 1". The number comes off, and ids made with it still count as seen.
- **The Blocked tab** in the Sheet (columns Company, Title starts with, Why): companies and title starts that never reach anyone. Jay adds rows himself, with no PR. A company also blocks names that start with the same words. It was filled once with our own agency's ads, Gazelle Global (an agency) and the title "Language Lead" (annotation gigs, not real roles). A row Jay deletes stays deleted. On a day the Sheet can't be read, those three apply. The feed's run step has the two Sheet secrets for this, and its log prints counts only.
- **General applications are skipped** (Jay, 16 Dec), such as "Don't See A Perfect Fit?", "General Application" and "Join our talent network".
- **Intern, campus and student roles are skipped** (Jay, 16 Dec). Whole words only, so "International" and "Internal" roles stay.
- **One copy per role.** Copies are joined by company plus title, then by the original ad they point to (an Ashby, Greenhouse or Lever ad, or a Getro company job page, never a careers home page that many roles share).
- **The feed and the watcher share one record.** The watcher skips a role the feed already sent (Jay's `seen_jobs.json`, same id). Every role the watcher sends is written to its memory tab ("sent" rows), and the feed reads those just before picking Jay's roles, so whichever runs first sends the role and the other doesn't. They are never added to the public `seen_jobs.json`.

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

- Every current client, Jay's own and colleagues', plus lapsed clients (they count as targets) and the clients that were on the old watcher list. Since the Patch split, rows whose Patch is Hugo aren't watched, and the finder's "watched in all" leaves them out. Jay, check and blank rows are watched.
- Past clients are not all watched. A past client joins the watch list automatically the first time one of its roles reaches Jay's Solana/Rust feed.
- Clients sit on the Sheet's Targets tab with a client Source, so they never get a TARGET tag in the feed.
- The watcher checks every new role with the same rule as Jay's feed. Since the Patch split that means every new role at a Patch = Jay company, and at a row whose Patch is check or blank only roles whose ad mentions Solana, SVM or Anchor. Each alert carries its CLIENT, MY CLIENT, PAST CLIENT or TARGET tag, with "(check)" when only the loose name matched.
- Only a PAST CLIENT tag from the exact name adds a company to the watch list automatically.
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

**Pages that aren't the company's jobs** (Jay, 22 Dec 2026):

- Each role the watcher reads carries its employer when the page says (the page's job data, the job board's company, or the apply link). Roles at other companies are skipped and counted.
- A page where most roles, and at least 3, belong to other companies is a job board, not the company's careers page (this is how cryptojobslist roles, and every jobs.solana.com role, came through under one company's name). A careers page whose feed is a blog, or a page on a job board whose feed lists every company's roles, isn't one either. The watcher clears the row's careers page and adds it to Rejected pages, and the finder looks again on its next run (where the job board lookup can find the company's own listing). Pages Jay confirmed are never dropped. Test runs change nothing.
- The watcher's message names each dropped page's company and the reason, once (the page is then in Rejected pages, so it isn't read or suggested again). A test run writes that message to the Test run tab.
- Every reader skips links to blog, news, press and research posts, and menu links like "See all jobs".

**Pages the finder never suggests again** (Jay, 16 Dec 2026):

- The Targets tab has two more columns. Suggested page is the page the finder last put in Careers URL. Rejected pages holds pages never to suggest again for that company (separated by spaces).
- A page Jay deletes or replaces goes into Rejected pages. So does a page the watcher dropped.
- A "needs Jay" row whose Careers URL Jay cleared becomes "no careers page", with "Jay checked, no careers page" in Evidence. This also covered the rows he cleared on 16 Dec. Job board lookups and the monthly recheck keep running. A page found at a recheck after Jay checked there was none goes to "needs Jay", never straight to watching.

**The finder's summary** says "2 newly watched this run, 209 watched in all" (Jay, 22 Dec: "2 watching" read like the watcher only watched 2). The total watched never sends a summary on its own.

**Company names in the Sheet** (16 Dec 2026):

- Rows are matched by exact name first, the same way as the CLIENT and TARGET tags. "X Labs" and "X Foundation" are two companies with their own rows. The looser match (which drops words like Labs, Foundation and Protocol) is only the fallback. Before 16 Dec the loose match came first, so a pair could share one row. Such a row is looked at again once.
- A company typed into the Targets tab twice is looked at once, from the first row. The copy gets "Listed twice" in Evidence and is named once in Jay's summary so he can delete it.

**Sector** (Jay, 15 Dec 2026): the Clients and Targets tabs have a Sector column, which is Jay's. It was filled once from his `Company_Sectors.csv`, imported into the Sheet as a tab, by exact name only. No match stays blank for Jay to fill. Never commit that file, and never write to the column again.

## Morning email (Jay, 16 Dec 2026)

Jay wants everything in his inbox by 8:30 UK time so he can use it for the day.

- **The morning runs start at 06:43 UK time.** A Claude scheduled task ("Morning runs for Jay's email (this session)") starts the feed and the watcher through GitHub's "run workflow" button, because GitHub's own schedules start hours late. The feed takes about 20 minutes and the watcher about 8, so the emails arrive around 07:05 to 07:15.
- **Paused from 25 Dec to 4 January** (Jay, 23 Dec), once the 24 Dec run checks out. GitHub's own schedules run meanwhile. A reminder on the evening of 3 Jan switches it back on, so it fires at 06:43 on 4 Jan (Jay, 28 Dec).
- **The task fires into this working session** (since 22 Dec), not a fresh session each morning. The first task started fresh sessions that couldn't reach the repo, so it failed every day from 18 to 22 Dec. That task is switched off, not deleted. If this session is busy at 06:43, the start waits until it is free.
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
