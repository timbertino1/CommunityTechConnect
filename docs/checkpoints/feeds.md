# Checkpoint: Event feeds (feature 002)

**Date:** 2026-11-09 (America/Chicago)
**Task:** T031 (`specs/002-event-feeds/quickstart.md` §2–§4)
**Deployed:** PR #179, `main` at 41e2fc3, Deploy site run 42636485522
**Result:** **Passed**. The one observation left open at launch (a newly published event appears
exactly once) was confirmed on live data on 2026-12-04 (below).

Owner decision (2026-11-09): check typical feed readers only; classic Outlook and Slack are not
part of this checkpoint. The feeds page still mentions them as options.

## Before deploy (§1–§2)

- `uv run pytest -q`: 1515 passed (353 security). Playwright: 102 passed.
- Build from real `data/` into two directories: 12 feeds (`all.xml` + 11 categories, largest
  5.5 KB) and `feeds/index.html`; the two builds' feed files were **byte-identical** (SC-007).

## Live (§3–§4)

| Check | Expected | Got |
|---|---|---|
| `curl -sI https://netechconnect.com/feeds/all.xml` | 200, Atom content type (R6) | **200**, `Content-Type: application/atom+xml; charset=utf-8` (the `_headers` rule wins over Pages' default, so no deviation) |
| Security headers on the feed | Site-wide CSP, HSTS, `nosniff`, Referrer-Policy | **All present**, same values as every page |
| Caching | Readers can revalidate | `Cache-Control: public, max-age=0, must-revalidate` + `ETag` |
| All 12 feed addresses | 200 | **12 × 200** |
| W3C Feed Validation Service, `all.xml` and `security.xml` (empty) | Valid Atom 1.0 | **Valid**, 0 errors, 0 warnings |
| `feedparser` on live `all.xml`, `software-dev.xml`, `security.xml` | `bozo` false; entries = upcoming events | **bozo false**; all: 5 entries (newest-listed first, each linking to the organizer's page), Software Development: 1, Information Security: 0 (valid, empty) |
| Autodiscovery on `https://netechconnect.com/` | `<link rel="alternate" type="application/atom+xml" … href="/feeds/all.xml">` | **Present** (FR-010) |
| Home page → `/feeds/` | ≤ 2 clicks (SC-004) | **1 click**: "Follow new events" in the hero, and "Follow" in every footer; `/feeds/` returns 200 |

## Observed after launch

- **First new items (confirmed 2026-12-04, T033).** Live `https://netechconnect.com/feeds/all.xml`
  has 9 entries, newest-listed first. Events published after launch each appear once, at the
  top, with the `published_at` their run recorded: Prairie Python Meetup (published
  2026-12-03T14:34Z, data PR #278) and NebraskaJS's "AI Loves Design Patterns (Too Much)"
  (2026-12-01T01:23Z, approved in review PR #272). The older entries kept their listed times
  through those rebuilds, so a rebuild with no change to them showed no new items (SC-001,
  SC-007). An event that had already ended by the build (Omaha Azure User Group, Dec 2) was
  correctly left out (SC-002). Events published before feature 002 still use `first_seen` as
  their listed time, as designed.

## Optional

- **A reader app.** Paste `https://netechconnect.com/` into any feed reader (Feedly, Inoreader,
  NetNewsWire, Thunderbird…) to confirm it offers "NETechConnect: all events". Optional; the
  validator and `feedparser` results above are what readers rely on.
