# BD Trigger Watcher

Watches target companies' own careers pages for new roles and tells Jay on
Telegram the same day. It's a BD signal, not candidate sourcing: a company
posting a role has hiring budget and an open door.

## Where the list lives

This repo and its Actions logs are public, so the client list, the target
list, each company's careers page and the watcher's memory live in Jay's
private Google Sheet, never in the repo. The log only ever shows counts.

The Sheet is the master copy: Jay edits clients and targets there. The
`PLEXUS_CLIENTS` and `PLEXUS_TARGETS` secrets are only a backup. They
filled the empty tabs once and are used for tags only on a day the Sheet
can't be read.

The Sheet has an **About** tab explaining every column. In short:

- **Clients** tab: one row per client, with a Status of current, mine,
  past, lapsed or closed. Changing the Status changes the client's tag.
  **Closed** means the company has shut down: tagged PAST CLIENT, never
  watched (its Targets row is set to "off"), never added back to the
  watch list, and never used as a name-drop.
- **Sector** (Clients and Targets tabs) is Jay's column. It was filled once
  from his Company_Sectors file, which he imports into the Sheet as a tab
  (File, Import, Insert new sheet). Only exact name matches are filled,
  cells that already have a Sector are left alone, and the tab is then
  renamed "Sectors (used)" so it is never applied again. The file itself
  is never committed.
- **Targets** tab: one row per company, targets and clients. Add a company
  by typing its name in a new row. The next run finds its website and
  careers page by itself.
- **Confidence**: high or medium rows are watched. Uncertain rows are
  flagged to Jay ("needs Jay") and not watched until he checks them.
- **Jay's hand checks** are picked up on the next run:
  - "no careers page" or "website not found": paste the careers page into
    Careers URL. It is marked "confirmed by Jay" and watched. For "website
    not found", adding the Website instead makes the next run look for
    the careers page.
  - "needs Jay": if the Careers URL is right, set Confidence to
    "confirmed by Jay". If it's wrong, paste the right one first.
  - Any other change to a row: clear its Status cell too, so the next run
    checks it again.
  - A careers page Jay put in is never replaced, only read.
- **Status "off"** stops watching a company without deleting it.

## What lives in this folder

| File | Purpose |
|---|---|
| `sync_targets.py` | Fills an empty Clients or Targets tab from the backup secrets, once. Every run, adds current, mine and lapsed clients from the Clients tab to the Targets tab. Past clients are added by the daily feed when one of their roles reaches Jay. Closed clients are never added, and their Targets rows are set to "off", the only change it makes to existing rows. Fills the Sector column once from Jay's imported sectors tab. |
| `discovery.py` | Finds each company's website, careers page and job platform, checks the page really belongs to the company, and saves it with a confidence level. |
| `watch.py` | Reads every "watching" row's careers page, remembers what it has seen, and alerts Jay to new roles. |
| `readers.py` | How each kind of careers page is read, cheapest way first. |
| `core.py` | Settings, role lanes and job ids. |
| `config.yaml` | Cooldown, role lanes and message wording. |

## How discovery works

1. **Website**: the Sheet's Website column if filled in, then the company's
   GitHub organisation, then likely web addresses (only accepted if the
   page names the company and talks about crypto).
2. **Careers page**: a Careers or Jobs link on the company's own website,
   then the platform behind it (Ashby, Greenhouse, Lever, Workable,
   Teamtailor, Getro, Notion or custom). If the site has no link, job
   boards named like the company are checked, full name first ("Nova
   Labs" tries nova-labs before nova, which can be another company).
3. **Checking**: a board is only trusted if the company's own website links
   to it, the board's own website matches the company's, or its ads name the
   company and talk about crypto. Anything else is marked "needs Jay".
   Its Evidence starts with the reason ("Needs you: ..."), so sorting the
   Evidence column groups them, and the Careers URL holds the best guess
   for Jay to confirm or correct.
4. **No careers page** or **website not found**: rechecked monthly, or on
   the next run once Jay adds a careers page or website. Each Telegram
   summary names the companies with no careers page, so Jay can check by
   hand.
5. **Bot checks and CAPTCHAs** are never bypassed. The row is marked
   blocked, with another route to try.
6. **The job boards the feed reads** (jobs.solana.com first, then the VC
   and ecosystem boards) are the other route. A row with no careers page,
   no website, a bot check, or needing Jay is looked up there once:
   - A listing with the **same website** and open roles is watched
     (confidence high).
   - A listing with **exactly the same name**, where one side has no
     website, is watched too but marked **"check"**, because names can
     clash. Its alerts say so. Jay confirms it or switches it off.
   - A row with no website gets one from jobs.solana.com when a company
     there has exactly the same name (also "check").
   - The listing is read through the company's own job platform when all
     its ads there point to one board. Otherwise the board's page for that
     company is read, which has every role in one place. When an ad sits on
     the company's own site, the Solana or Rust check reads the board's
     copy of it first, then the company's page. Alerts link to the
     company's own ad.
   - Watched companies whose own page waits for the Claude step, or whose
     ads on the board sit on another job board (they moved, or have two),
     are read from the board's listing instead. Pages Jay confirmed are
     never moved.

A company typed into the Targets tab twice is looked at once, from the
first row. The copy gets "Listed twice" in Evidence so Jay can delete it.
Names are matched exactly first, so "Nova Labs" and "Nova Foundation" are
two companies with their own rows. Before 16 Dec 2026 the second one's
results went into the first one's row, so a row mixed up that way is
looked at again once.

Jay gets a Telegram summary listing the companies that need him, grouped
by reason.

## How watching works

1. Only rows with Status "watching" and Confidence high, medium, "check"
   or "confirmed by Jay" are read. Alerts from a "check" row say "Matched
   on name only, check it's the right company".
2. **Cheapest way first**: the platform's public job feed (Ashby,
   Greenhouse, Lever, Workable and others), then the page's own job data
   (Getro, RSS, JSON in the page), or a job board's listing for the
   company, read through the board's own search. Pages that only list jobs as text need
   the Claude step, which stays off until Jay approves its monthly cost.
   Until then those pages are only measured (size and how often they change)
   so the cost can be worked out.
3. The first time a company is read, its current roles are remembered
   silently. After that, only new roles are sent. When a company's careers
   page changes (moved to a job board, or Jay pastes a new one), it is read
   silently once more, so its open roles aren't sent again. The same
   happens when a company read in the last week comes back with none of the
   roles it had (3 or more on both reads): its roles got new ids, they are
   not new roles. Smaller companies, and companies not read for over a
   week, alert as usual.
4. **Jay's rule first.** Every new role goes through the same Solana or
   Rust check as Jay's job feed, reading the full ad. Roles that don't
   match are remembered and never sent, so big clients only alert on
   matching roles. If the ad can't be read, it is tried again on the next
   two runs. After that, a role at Jay's own client, a past client or a
   target is sent once, marked "Couldn't read the ad, check by hand", with
   its title and link. A colleague's client's role is dropped. A run that
   uses up its read budget doesn't count as a try.
5. Each alert carries its tag: CLIENT (check owner before contacting), MY
   CLIENT, PAST CLIENT or TARGET. Tags come from the Sheet's Clients and
   Targets tabs. They appear in Telegram only, never in the log.
6. New roles are sorted into lanes (engineering, legal and compliance,
   BD and sales, ops, other). At most one instant alert per company per
   week, the rest go into a digest. At weekends everything goes into the
   digest.
7. A page that shows a bot check is marked blocked and never bypassed. A
   page that has gone is looked for again by discovery. If Jay confirmed
   it himself, he is told once, not on every run, and the row is set to
   "needs Jay". He hears again only for a different page, or if the page
   comes back and goes again.
8. If more than a quarter of pages can't be read in one run, Jay gets a
   warning.
9. Everything sent to Jay's Telegram is also emailed to him as one email
   at the end of the run (Jay, 16 Dec 2026), once the Gmail secrets are
   set. The morning run is started at 06:43 UK time by a scheduled task,
   because GitHub's own schedules start hours late. The afternoon run is
   the 15:30 UTC schedule. A second run waits for the first, never runs
   alongside it.

The watcher's memory (roles seen, last alert, page sizes) is kept in the
Sheet's "Watcher memory" tab. Roles not seen for 180 days are forgotten.

## How it runs

GitHub Actions, twice daily at 06:30 and 15:30 UTC, or by hand from
Actions, BD Trigger Watcher, Run workflow. Tick "Dry run" to send nothing
to Telegram. Discovery still fills in the Sheet. Discovery's summary and
the alerts the watcher would send go to the Sheet's "Test run" tab instead
(roles posted in the last week count as new), and the watcher's memory is
not changed. A test run can't wait for later runs, so ads it can't read
show up straight away, marked "Couldn't read the ad, check by hand".

Discovery checks up to 50 companies a run, so a full first pass of about
330 companies takes 3 to 4 days of scheduled runs, or less when run by
hand.

## Secrets required

- `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`
- `GOOGLE_SERVICE_ACCOUNT_JSON`, `SHEET_ID`
- `PLEXUS_TARGETS`, `PLEXUS_CLIENTS` (backup only)

## Out of scope

- No LinkedIn scraping.
- No outreach. Alerts only, Jay writes the messages.
