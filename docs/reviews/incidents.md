# Incidents

Anything that got past the checks: an outage, a failure nobody noticed, or a security gap.
Each gets a short entry within a week (rule 5 in
[quarterly-security.md](quarterly-security.md#between-reviews-rules-for-every-change)), newest
first. The last line of each says what catches it now; if the answer is "nothing", fixing that
comes next.

## 2026-12-26 to 2027-01-01: two new security checks whose results nobody saw

- **What:** Scorecard (#362) never started: the repository's allowed-actions list doesn't
  include its action, so GitHub refused the run. CodeQL (#360) ran fine, but its first
  analyses on `main` opened 10 alerts that nobody looked at, and #360 had said there were none.
- **Noticed:** at the 2027 Q1 security review, step 1.
- **Unnoticed for:** 6 days (CodeQL) and 3 days since Scorecard's first scheduled run.
- **Fix:** CodeQL's alerts were read: 8 false positives dismissed with a reason, 2 fixed. The
  owner allows Scorecard's action. See [security-2027-Q1.md](security-2027-Q1.md), F1 and F2.
- **Caught now by:** rule 8 (a new or changed workflow is run once and its output read), and
  the quarterly step 1, which reads the code-scanning alerts and the last Scorecard runs.

## 2026-12-26: hidden text could get past the sanitizer

- **What:** variation selectors (U+FE00-FE0F, U+E0100-E01EF) are invisible, and Unicode classes
  them as combining marks, so the sanitizer kept them. A hidden instruction encoded in them
  survived `to_plain_text` intact on its way to the AI and to stored event text.
- **Noticed:** by the security plan's AI-era review (step 6), before any known use.
- **Unnoticed for:** since the sanitizer was written (October 2026). No stored event contains a
  run of selectors.
- **Fix:** the sanitizer drops the 8-bit selectors and keeps one basic selector at most; the AI
  boundary drops every invisible character (PR #363).
- **Caught now by:** `tests/security/test_ai_era_injection.py`, whose corpus of techniques is
  refreshed at each quarterly review (step 3b).

## 2026-12-11 to 12-26: the AI second opinion stopped answering

- **What:** OpenAI shut down `gpt-5-nano` on Dec 11. Every AI call from Dec 15 (the first after
  the shutdown) returned 404. Undecided events went to review instead, so nothing wrong was
  published, and newsletters weren't read.
- **Noticed:** Dec 25, while writing the build log.
- **Unnoticed for:** 10 days of failed calls (47 in all).
- **Fix:** switched to `gpt-6-luna` (PR #357).
- **Caught now by:** the `ai-failing` alert in the Discovery health issue after 3 failed calls
  in a row (PR #359).

## 2026-12-10 to 12-17: discovery stopped for a week

- **What:** a correction in `data/overrides.yaml` pointed at an Eventbrite event the bot had
  deleted after it ended, and the data check rejected every run. 15 runs in a row failed.
- **Noticed:** Dec 17, while reviewing open PRs.
- **Unnoticed for:** 7 days. None of the 15 failed runs updated the health issue: when
  "Validate data" fails, every later step is skipped, including the health update. The one
  alert ("main's data was 128 hours old", Dec 15) came from the weekly hunt, which happened to
  succeed.
- **Fix:** the bot deletes a correction along with its event (PR #311).
- **Caught now by:** the integration tests for overrides of deleted events, and the health
  issue's `run-failed` alert: a run that stops now puts main's data back, updates the issue
  anyway and says which step it stopped at (PR #368).

## 2026-12-17: a dependency update undid a security fix

- **What:** Dependabot's eslint update moved `minimatch` back to 11.0.9, which has a known
  low-severity flaw. The review saw the downgrade and called it harmless without checking.
- **Noticed:** GitHub's Dependabot alert, after the merge.
- **Unnoticed for:** hours.
- **Fix:** `minimatch` pinned to 11.0.10 through `overrides` (PR #319).
- **Caught now by:** rule 2 (any backwards move is checked against advisories before merging),
  and the daily Security status issue, which lists low and moderate advisories that CI lets
  through.

## 2026-10-20 to 12-18: the weekly hunt never had its Eventbrite key

- **What:** the secret existed, but `discover-sources.yml` never passed `EVENTBRITE_TOKEN` to
  the step, so every Eventbrite organizer the hunt found failed in a fraction of a second.
- **Noticed:** Dec 18, while looking into why local security groups weren't being found.
- **Unnoticed for:** about 2 months, since the weekly hunt began.
- **Fix:** the workflow passes the token (PR #321).
- **Caught now by:** the discover steps' `--settings-report` and the health issue's
  `setting:<name>` alert (PR #359).
