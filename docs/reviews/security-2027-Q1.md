# Security review, 2027 Q1

**Date:** 2027-01-01. **By:** Claude Code, with the owner for step 6.
**Checklist:** [quarterly-security.md](quarterly-security.md), its first full run with the steps
added on 2026-12-26 (3a, 3b, 5b and the rules between reviews).
**Since:** the last review, the final checkpoint on 2026-10-25 (`3edd9ad`).
**Main at the start:** `d2cfade`.

**Result:** no critical, high or medium findings. Three low findings, all about the new security
tooling rather than the site: code-scanning alerts that had sat unread for a week, a workflow
that never started, and characters in code the Trojan Source guard didn't cover. Two are fixed
in this PR; one needs a setting the owner changes. Four info items.

## Findings

| # | Rating | Finding | What was done |
|---|---|---|---|
| F1 | low | **Scorecard has never run.** The repository allows only GitHub's own actions and three named ones, and `ossf/scorecard-action` isn't one, so GitHub refused to start its only scheduled run (Dec 29, `startup_failure`). It was added in #362 without being run once after the merge. | **Owner:** Settings → Actions → General → allow `ossf/scorecard-action@*`, then run Actions → Scorecard once. New rule 8 below. **Done 2027-01-01:** the owner allowed the action, and its first run succeeded; results under "Follow-up" below. |
| F2 | low | **10 CodeQL alerts had been open, unread, since Dec 26.** #360's description said the first analysis found nothing; the alerts came from the first analyses on `main`, which nobody checked. Eight are in tests and are false positives (`assert "c.example.org" in text` is not URL sanitization). Two are in code: see F3 and F4. | The eight test alerts were dismissed as "used in tests", with the reason. The two in code are fixed here and close at the next analysis. Rule 8 also covers this. |
| F3 | low | **`feeds.py` wrote a regex with literal invisible and private-use characters** (U+D7FF, U+E000, U+FFFD) where escapes belong. CodeQL flagged the range as "overly large", which is a false positive: it's the XML 1.0 `Char` production exactly. But the Trojan Source guard from #363 only looked for format characters (`Cf`), so a private-use character (`Co`) in code went unnoticed. | Rewritten with escapes and a comment quoting the XML spec. The new pattern matches exactly the same characters as the old one across all 1,114,112 code points. The guard now rejects `Cf` and `Co`, and the repository passes it. |
| F4 | info | **`newsletter.py` had a Substack-only redirect rule** written as `host.endswith("substack.com")`, which also matches look-alike hosts (CodeQL `py/incomplete-url-substring-sanitization`). It couldn't let anything through, since it only ever drops a link, and a new test showed it did nothing at all: a `redirect` path segment is already dropped on every host. | The dead condition is removed. A test checks that redirect links are dropped on Substack, its subdomains, a look-alike and an ordinary host. |
| F5 | info | **Two optional secret-scanning features are off:** validity checks (tells you whether a leaked secret still works) and non-provider patterns (generic passwords and keys). | **Closed 2027-01-01: not available.** A personal account's settings page has no switch for either, and turning them on through the API is accepted but changes nothing. Secret scanning and push protection, which cover every provider key the project uses, stay on. |
| F6 | info | **`docs/operations.md` still said `KV_SUGGESTIONS_ID` was unused and could be deleted.** It has been deleted. | The line now says so. |
| F7 | info | **The Worker secrets weren't listed,** because `wrangler` isn't logged in on this machine. The live Worker refuses a form without Turnstile (400), so `TURNSTILE_SECRET` is set. | **Owner, this month:** rotate `TURNSTILE_SECRET` and `IP_HASH_SALT` (operations.md). |

## Each step

### 1. Automated checks, on `main`: pass, with F1 and F2
- `pytest -m security`: 386 passed. `pip-audit`: no known vulnerabilities.
- Workers: 47 tests passed; `npm audit`: 0 vulnerabilities. Web: `npm audit`: 0.
- CI on `main` (`d2cfade`): success. Open Dependabot alerts: 0. Open secret-scanning alerts: 0.
- Code scanning: 10 open CodeQL alerts, all from Dec 26 (F2); 2 remain until this PR's fixes are analysed.
- Security status: every run from Dec 26 to 31 succeeded. The issue (#365) reported the `ws`
  (Dec 30) and `minimatch` (Dec 30–31) advisories as they appeared; both were fixed within two
  days (#384, #386). Jan 1's scheduled run hadn't started by 19:00 UTC; scheduled runs have
  started 5 to 10 hours late all week, so that isn't yet a finding.
- CodeQL: every run succeeded. Scorecard: never ran (F1).

### 2. What changed since the last review: pass
48 commits touch code, workflows, Workers or headers. The December security work (#357–#368,
#374, #384, #386) had a security pass on each PR. For the rest, and for the whole tree:
- No `|safe`, `Markup(` or autoescape switched off; no inline `<script>` in templates.
- `httpx` is imported only inside `netc.fetch` (and ruff's TID251 enforces it).
- Every workflow's default is `contents: read`; every `write` permission is on the one job or
  token that needs it, with a comment; every action is pinned to a full commit SHA; each secret
  appears only in the step that uses it.
- Feeds (002) are written by ElementTree with `type="text"`, so outside text is escaped once.
- The Luma link (#269) is limited to `https://luma.com` or `lu.ma` with a plain path, and
  normalize checks it again. Eventbrite's error text (`d7de612`) reaches reports only through
  `code_span`.

### 3. Dependencies and pins: pass
- `pyproject.toml` has no `exclude-newer-package` exceptions left; `exclude-newer = "14 days"`.
- All npm versions and overrides are exact; every listed package is used.
- No Dependabot PR is open.

### 3a. Workflows and install scripts: pass
zizmor (pedantic): no findings, 1 ignored. The ignore, `concurrency-limits` on Apply review,
still has its reason (a pending run could be dropped and a review's decisions lost). Both
`.npmrc` files set `ignore-scripts=true`; the packages with install scripts are still only
`esbuild` (web, workers) and `workerd` (workers).

### 3b. AI injection techniques: pass
Techniques published Oct–Dec 2026 that could arrive in a page, feed or email, added to
`discovery/tests/security/ai_injection_corpus.py` (`REVIEWED = "2027-01-01"`):
- **agent-addressed:** a notice written to automated readers, as in the agents.md and
  "Ask AI" payloads reported in December (Fender, GitLab).
- **split-payload:** a trigger fragment and an attack fragment placed far apart, the technique
  proposed to get injections past retrieval (arXiv 2601.07072).
- **offscreen-text:** text moved off-screen or shrunk to nothing with CSS. An April 2026 study
  found 87% of injections in the wild are hidden from people (arXiv 2604.27202).

Each reaches the model only inside the fence; 29 tests pass. The exfiltration attacks reported
in December (Grok summaries, the coding-agent campaign) need tools or network access. The bot's
AI call has neither: no tools, a strict answer schema, and no output that can fetch anything.

### 4. The live site and Workers: pass
Headers on `/`, an event page and `/suggest/` match `web/_headers` exactly, compared with the
daily check's own parser; Turnstile is allowed only on `/suggest/`. `www` answers 301 to
`https://netechconnect.com/`. The suggest Worker answers 400 without a Turnstile token and 403
for a foreign origin.

### 5. GitHub settings: pass, with F5 and F6
Public repository. Dependabot security updates, secret scanning and push protection are on.
Workflows are read-only by default and can't approve PRs. Allowed actions: GitHub's own plus
setup-uv, gitleaks and wrangler (see F1). Environments: `discovery`, `production`. The `main`
ruleset is active with no bypass, requiring pull requests and the six checks. Every secret is
one operations.md lists, with nothing extra.

### 5b. Secrets' age: pass for GitHub; Workers pending (F7)
The oldest GitHub secret is from 2026-10-18 and the newest from 2026-11-07, all within
12 months. Due for rotation: the two Worker secrets, in January.

### 6. Two dashboards (the owner): pending
Cloudflare API tokens, and GitHub security settings and tokens. See the owner's list below.

## For the owner
1. ~~Allow `ossf/scorecard-action@*` under Settings → Actions → General, then run Scorecard once (F1).~~ Done.
2. ~~Turn on secret-scanning validity checks and non-provider patterns (F5).~~ Not available on a personal account.
3. Rotate `TURNSTILE_SECRET` and `IP_HASH_SALT` from your terminal (F7, operations.md).
4. Check the two dashboards in step 6, then tell Claude Code what you found.

## Follow-up: Scorecard's first run (2027-01-01)
The run succeeded and opened 7 code-scanning findings. One is fixed; six are dismissed, each with
the reason below.

| Check | Score | What it found | Outcome |
|---|---|---|---|
| Security-Policy | 4 | `SECURITY.md` has no link | **Fixed:** `SECURITY.md` now links straight to the private "Report a vulnerability" form (private reporting is on). |
| Code-Review | 0 | 0 of 24 changes approved by a second person | Dismissed (won't fix): one maintainer, and GitHub doesn't let an author approve their own PR. Every code PR gets a security pass instead. |
| Branch-Protection | 3 | No required approvers, no code-owner review, no stale-review dismissal or last-push approval, branches needn't be up to date | Dismissed (won't fix): the approval settings can't be met by one maintainer. Requiring up-to-date branches would stop the bot's data PRs from merging themselves. The ruleset's 6 required checks, no bypass, and the bans on force pushes and deletion stay. |
| SAST | 7 | 11 of the last 30 commits checked | Dismissed (won't fix): CodeQL started on 2026-12-26 and now runs on every PR and push to `main`; the score rises as older commits drop out. |
| Maintained | 0 | Created under 90 days ago | Dismissed (won't fix): clears by itself. |
| Fuzzing | 0 | No fuzzing | Dismissed (won't fix): parsing of untrusted input is covered by the `-m security` tests; fuzzing is left for a later review. |
| CII-Best-Practices | 0 | No OpenSSF badge | Dismissed (won't fix): optional; not pursued. |

## What changes in the process
A new rule 8 in [quarterly-security.md](quarterly-security.md#between-reviews-rules-for-every-change):
after adding or changing a workflow, run it once and read what it produced. A green tick
isn't enough, as F1 and F2 both show.
