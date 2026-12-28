# Contract: Scheduled Workflows and the Review Pull Request

## Workflows (`.github/workflows/`)

| Workflow | Trigger | Permissions | Secrets (Environment `discovery`) | Does |
|---|---|---|---|---|
| `ci.yml` | `pull_request`, `push` to `main` | `contents: read` | none | Tests, lint, type check, schema validation of `data/`, `pip-audit`, `npm audit`, gitleaks, zizmor (workflow security lint, `pedantic`), accessibility check on built site |
| `discover-events.yml` | `schedule` twice daily (11:00 and 23:00 UTC) + manual | `contents: read` (writes via App token) | OpenAI, Cloudflare KV token, GitHub App key | Pull suggestions/newsletters from KV, run connectors, classify, de-dupe, update data; open/update the **daily data PR** (auto-merge) |
| `discover-sources.yml` | `schedule` weekly + manual | same | + search API key | Run finders, evaluate candidates, resolve mentions, gap checks; update the health issue |
| `review-pr.yml` | `push` to `main` changing `data/review/queue.json` + manual | `contents: read` (writes via App token) | GitHub App key | Open, update or close the **review PR** from main's queue, so items a run finds are listed once its data PR merges |
| `apply-review.yml` | `push` to `main` | `contents: read` (writes via App token) | GitHub App key | Look up the merged PR for the pushed commit; if it is the `review/open` PR authored by the App and merged by an admin, apply its decisions; otherwise exit |
| `deploy.yml` | `push` to `main` | `contents: read`, `deployments: write` | Cloudflare Pages token | Build static site and deploy |
| `deploy-workers.yml` | `push` to `main` changing `workers/**` + manual | `contents: read` | Cloudflare Workers token (Environment `production`) | Test and deploy both Workers |
| `codeql.yml` | `pull_request`, `push` to `main` (both skip `data/` and `docs/`-only changes), weekly + manual | `contents: read`; the job adds `security-events: write` to upload results | none | CodeQL `security-extended` analysis of Python, JavaScript/TypeScript and the workflows; results in the Security tab and on PRs |
| `security.yml` | `schedule` daily (13:17 UTC) + manual | `contents: read` (writes via App token, `issues: write` only) | GitHub App key | Audit main's locked dependencies at every severity (pip-audit, `npm audit` for web and workers), check the live headers against `web/_headers`, the `www` redirect and the suggestion Worker's refusals; rewrite the pinned **Security status** issue and comment when the list of problems changes |
| `scorecard.yml` | `schedule` weekly (Mondays) + manual | `contents: read`; the job adds `actions: read` and `security-events: write` | none | OpenSSF Scorecard of the project's supply-chain practices; results to the Security tab, not published elsewhere (`publish_results: false`) |

Rules: all third-party actions pinned to full commit SHA; no `pull_request_target`; fork PR
workflows require approval; scheduled jobs use `concurrency` groups so runs never overlap; each
job has a timeout (discovery ≤ 60 min).

## Daily data PR

- Branch `bot/data-<date>`, created and updated by the GitHub App.
- Contains only machine-written files under `data/` (CI rejects bot PRs that touch anything else).
- Auto-merges after CI passes. No human action needed. This is allowed by the constitution
  v1.1.0 exception for bot PRs that change only `data/`.
- `discover-events.yml` runs twice daily (11:00 and 23:00 UTC) so a delayed or skipped
  scheduled run still keeps every source within 24 hours (FR-002).

## Review PR

- Branch `review/open`, title `Review: N items (events, sources, suggestions)`. Created or
  updated by `review-pr.yml` whenever main's review queue changes and items are pending (an
  unticked PR is refreshed at most daily); no PR when nothing is pending. Visitor notes never appear in it.
- Its only file change is `data/review/open.json` (the `rev_` ids included in this PR). Data PRs
  never modify that file, so the two kinds of PR cannot conflict. It is never set to auto-merge;
  only the owner merges it.
- Body has one block per item, each with an approve and a reject checkbox:

```markdown
**Event** · `Omaha AI Night` — Thu, Nov 12, 2026, 6:00 PM CT · Omaha · AI & ML · `rev_ab12cd34ef56`
Held: `new event from a probationary source` · from Example Coworking · [original page](<https://…>)
- [ ] approve
- [ ] reject

**Source** · `Lincoln Rust Users (https://…)` · found via web search · detected: iCal · `rev_0a1b2c3d4e5f`
Held: new source · sample events: 3
- [ ] approve
- [ ] reject
```

- Text from other sites (titles, reasons) is shown in code spans, which can't contain a
  backtick: it can't fake an item header, a `rev_` id or a checkbox, and GitHub doesn't turn
  it into mentions, links or images. The PR is never rewritten once any box is ticked.
- At merge: **approve** ticked → approved; **reject** ticked → rejected; neither or both ticked →
  stays pending and reappears in the next review PR. Closing without merge leaves everything
  pending. An event item whose event ends first is marked `expired` by the next discovery run
  (nothing left to decide) and drops out; it counts as neither approved nor rejected.
- `apply-review.yml` (on `push` to `main`, so it can use the `main`-only Environment) finds the
  merged PR for the commit and validates: PR head branch is `review/open`, PR author is the App,
  merger has admin role, the description was not edited after the merge, each `rev_` id is in
  the PR's `open.json` snapshot and still pending. It then updates `review/queue.json`, event `review_state`, source
  counts, and applies promotion/pausing rules (FR-018), committing via a follow-up data PR on
  branch `bot/apply-review-<short-sha>` that auto-merges under the same data-only rule.

## Health issue

- One pinned issue titled `Discovery health`, opened by the App and edited in place after every
  discovery run (edits don't notify anyone, so this costs the owner nothing), including a run
  that stopped partway: that run first puts main's data back (none of its own reached main, and
  it may not be valid), and the issue names the step it stopped at.
- Sections: failing sources, quiet groups, unresolved mentions, new sources this week by
  channel, AI and search spend vs. budget, schedule status (including whether the scheduled
  workflows are still switched on), and the monthly check (where to log it, and the sources
  discovery added by channel).
- Includes a **Sources** table listing every source: name, status, trust, how it was found,
  last successful check, events found last run, consecutive failures (FR-042).
- When something needs action, posts a **new comment** mentioning the owner (comments notify;
  issue edits do not), at most one per day (FR-044, SC-010).
- Needs action: the run stopping at a step (`run-failed`), an active source failing 2 runs in
  a row, items waiting for review, main's
  data more than 36 hours old before the run, a scheduled discovery workflow switched off
  (GitHub does this after 60 days without activity, research R1; read with the workflow's own
  `actions: read` token, T145), the last 3 or more AI calls giving no usable answer (read from
  `data/cache/ai/`), a setting the discover step needs not reaching it (the step writes a
  `--settings-report` of names and true/false only), or the first week of a month (the monthly
  check, T143). A problem already reported is repeated only after
  7 days; a new one is reported at the next run (still at most one comment a day). Each comment
  ends with a hidden `<!-- netc-health-alert: … -->` marker listing what it reported. Only the
  App's own issue and comments are read.
