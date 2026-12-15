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
| `watch.py`, `core.py` | The watcher itself (being rebuilt to read from the Sheet). |
| `config.yaml` | Cooldown, role lanes and message wording. |

## How discovery works

1. **Website**: the Sheet's Website column if filled in, then the company's
   GitHub organisation, then likely web addresses (only accepted if the
   page names the company and talks about crypto).
2. **Careers page**: a Careers or Jobs link on the company's own website,
   then the platform behind it (Ashby, Greenhouse, Lever, Workable,
   Teamtailor, Getro, Notion or custom). If the site has no link, job
   boards named like the company are checked.
3. **Checking**: a board is only trusted if the company's own website links
   to it, the board's own website matches the company's, or its ads name the
   company and talk about crypto. Anything else is marked "needs Jay".
4. **No careers page** or **website not found**: rechecked monthly, or on
   the next run once Jay adds a careers page or website. Each Telegram
   summary names the companies with no careers page, so Jay can check by
   hand.
5. **Bot checks and CAPTCHAs** are never bypassed. The row is marked
   blocked, with another route to try.

Jay gets a Telegram summary listing the companies that need him.

## How it runs

GitHub Actions, twice daily at 06:30 and 15:30 UTC, or by hand from
Actions, BD Trigger Watcher, Run workflow. Tick "Dry run" to update the
Sheet without sending anything to Telegram. The summary it would have
sent goes to the Sheet's "Test run" tab instead.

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
