# Quarterly security review

When the independent pre-launch review (T140) was withdrawn on 2026-10-25, the owner asked for
constant internal review instead. Day to day, that's the automated checks on every pull request
and the security pass Claude Code does on every code change. Every quarter, this review steps
back and checks the whole system again.

**Every day** (added 2026-12-26), the `security.yml` workflow audits main's locked dependencies
at every severity, checks the live site's headers, the `www` redirect and the suggestion
Worker's refusals, and rewrites the pinned **Security status** issue. It comments when the list
of problems changes, mentioning the owner when something new appears. A new advisory against
code already on main no longer waits for an unrelated pull request to fail. Each quarterly
review starts by reading that issue and its comments since the last review.

**When:** the first week of January, April, July and October. The Discovery health issue
reminds the owner (the `security-review` item) and comments once.
**Who:** Claude Code runs it ("run the quarterly security review"); the owner checks two
dashboards (step 6). It takes about an hour.
**Record:** each review goes in `docs/reviews/security-<YYYY>-Q<n>.md` and gets a line in the log
at the end of this file. The first full review is [security-review.md](security-review.md)
(T139, Oct 2026), and its list of good places to start still applies.

## Between reviews: rules for every change

These hold all the time, not just at the quarterly review (added 2026-12-26, security plan
step 8; rule 8 added at the 2027 Q1 review).

1. **A security pass on every change to code, workflows, Workers or headers.** Before the owner
   is asked to merge, the diff is read for what it could weaken, and the PR says what was
   checked. CI's checks are the floor, not the review.
2. **Any dependency that moves backwards is checked against its advisories before merging.**
   A Dependabot update can downgrade a package it didn't name (eslint took `minimatch` back to a
   version with a known flaw on Dec 17). Dependabot batches are merged one PR at a time, with
   `main`'s checks passing after each.
3. **New advisories:** high or critical ones block every PR, so they are fixed before anything
   else. Low and moderate ones show in the Security status issue; fix them within a week, or
   write down why not.
4. **Failing safely isn't enough.** Anything that can stop working while the site carries on
   (an outside service, a secret, a model, a fallback) must also say so in the Discovery health
   issue or the Security status issue. Two failures in December ran for weeks because they
   failed safely and silently.
5. **Every incident gets a short write-up** in [incidents.md](incidents.md) within a week:
   anything that got past the checks, whether an outage, a silent failure or a security gap.
   What happened, how it was noticed, how long it went unnoticed, the fix, and what now catches
   it. If nothing new catches it, that's the next change to make.
6. **Outside sites' protections are respected.** If a site blocks the bot, its source is
   paused; the bot never poses as something else to get through (NETA, Dec 17).
7. **Security work goes in the build log** (`docs/journey/build-log.html` and its artifact),
   like any other work.
8. **A new or changed workflow is run once, and its output read.** A green tick isn't enough:
   at the 2027 Q1 review, Scorecard had never started (an allowed-actions setting) and CodeQL's
   first alerts had sat unread for a week. Look at what it produced: the issue, the alerts, the
   uploaded results.

## The checklist

Each step says what to run or look at, and what counts as a pass. A failure is a finding:
rate it critical, high, medium, low or info, as in T139. Fix critical and high ones before
anything else; agree the rest with the owner.

### 1. Automated checks, on `main`

```bash
cd discovery && uv sync --locked && uv run pytest -m security && uv run pip-audit
cd ../workers && npm ci && npx vitest run && npm audit --audit-level=high
cd ../web && npm ci && npm audit --audit-level=high
gh run list --workflow ci.yml --branch main -L1      # gitleaks and the rest, on the latest commit
gh api repos/timbertino1/CommunityTechConnect/dependabot/alerts --jq '[.[]|select(.state=="open")]|length'
gh api repos/timbertino1/CommunityTechConnect/secret-scanning/alerts --jq '[.[]|select(.state=="open")]|length'
gh api repos/timbertino1/CommunityTechConnect/code-scanning/alerts --jq '[.[]|select(.state=="open")]|group_by(.tool.name)|map({tool: .[0].tool.name, open: length})'
gh run list --workflow security.yml --branch main -L 7   # the daily Security status runs
gh run list --workflow codeql.yml --branch main -L 3
gh run list --workflow scorecard.yml --branch main -L 3
gh issue view 365 --comments                             # Security status, and its changes since last time
```

Pass: every test passes, no audit finds a high or critical advisory, CI on `main` is green, the
last week of Security status runs all succeeded and the issue says nothing needs attention,
dependabot and secret-scanning alerts are 0, and there are no open CodeQL alerts (one can also
be dismissed with a written reason). Scorecard alerts are suggestions, not failures: read each
one, fix it, or dismiss it with a reason; any that point at a real weakness is a finding.

### 2. What changed since the last review

```bash
git log --oneline <last review's commit>..main -- discovery/src workers .github web/_headers web/js
```

Read each change against the threat summary in
[plan.md](../../specs/001-event-aggregator/plan.md) and the contracts in
`specs/001-event-aggregator/contracts/`. Look hardest at:
- anything that fetches a URL (`discovery/src/netc/fetch/`, finders, connectors): it must go
  through `SafeHttp` or `SafeApi`;
- anything that puts outside text into a page (`pipeline/sanitize.py`, `site/build.py`,
  templates): no `|safe`, and no new inline script;
- the Workers (`workers/suggest/`, `workers/inbox/`): every check still in front of every write;
- workflows: permissions still `contents: read` by default, actions pinned to a full SHA, and
  secrets only in the jobs that need them.

Pass: no change weakens a control, or each one that does is a finding.

### 3. Dependencies and pins

- `discovery/pyproject.toml`: each `exclude-newer-package` exception (a package allowed newer than
  the 14-day rule, for a security fix) is still needed. Remove any whose date is now past 14 days.
- `.github/workflows/*.yml`: each action is pinned to a full commit SHA, with the version in a
  comment. Dependabot proposes updates; check that none is waiting more than a month.
- `web/package.json` and `workers/package.json`: exact versions, no package that nothing uses.

### 3a. Workflows and install scripts

```bash
cd discovery && uv run zizmor --persona=pedantic ../.github/workflows   # CI runs this on every PR
grep -rn "zizmor: ignore" ../.github/workflows
cd ../web && grep -x "ignore-scripts=true" .npmrc && npm query ':attr(scripts, [postinstall]), :attr(scripts, [install]), :attr(scripts, [preinstall])' | grep '"name"'
cd ../workers && grep -x "ignore-scripts=true" .npmrc && npm query ':attr(scripts, [postinstall]), :attr(scripts, [install]), :attr(scripts, [preinstall])' | grep '"name"'
```

Pass: zizmor reports nothing; each `zizmor: ignore` still has a comment giving a reason that
still holds; both `.npmrc` files still turn install scripts off; and the packages with install
scripts are still only `esbuild` and `workerd`. A new one is a finding until someone checks that
it works without its script.

### 3b. AI injection techniques

Read about prompt-injection and text-smuggling techniques published since the last review
(for example new ways to hide text from people, or to fake a model's own message format). Add
each one that could arrive in a page, feed or email to
`discovery/tests/security/ai_injection_corpus.py`, set `REVIEWED` to today, and run
`uv run pytest tests/security/test_ai_era_injection.py`.

Pass: every payload reaches the model only as fenced, visible data; no smuggled message can be
decoded from what is sent; and publishing and trust still don't import the AI module.

### 4. The live site and Workers

```bash
curl -sI https://netechconnect.com/            # and /suggest/ and an event page
curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' https://www.netechconnect.com/
curl -s -o /dev/null -w '%{http_code}\n' -X POST -H 'Origin: https://netechconnect.com' \
  -H 'Content-Type: application/json' --data '{"url":"https://example.org/"}' \
  https://netc-suggest.tim-bertino.workers.dev/suggest
curl -s -o /dev/null -w '%{http_code}\n' -X POST -H 'Origin: https://evil.example' \
  -H 'Content-Type: application/json' --data '{"url":"https://example.org/"}' \
  https://netc-suggest.tim-bertino.workers.dev/suggest
```

Pass: the headers match
[contracts/site-urls.md](../../specs/001-event-aggregator/contracts/site-urls.md) exactly
(Turnstile allowed only on `/suggest/`); `www` answers 301 to the main address; the suggest
Worker answers 400 without a Turnstile token and 403 for a foreign origin.

### 5. GitHub settings

```bash
R=repos/timbertino1/CommunityTechConnect
gh api $R --jq '{visibility, sa: .security_and_analysis}'
gh api $R/actions/permissions/workflow
gh api $R/actions/permissions/selected-actions
gh api $R/environments --jq '[.environments[].name]'
gh api $R/rulesets/$(gh api $R/rulesets --jq '.[0].id') --jq '{enforcement, bypass: (.bypass_actors|length), rules: [.rules[].type]}'
gh secret list; gh secret list --env discovery; gh secret list --env production; gh variable list
```

Pass: Dependabot security updates, secret scanning and push protection on; workflows read-only
by default and unable to approve PRs; only GitHub's actions plus the named ones allowed; the
`main` ruleset active with no bypass, requiring all six checks; and every secret listed in
[operations.md](../operations.md#secrets-what-they-are-and-how-to-rotate-them), with nothing
extra.

### 5b. Secrets' age

```bash
R=repos/timbertino1/CommunityTechConnect
for env in discovery production; do
  gh api $R/environments/$env/secrets --jq ".secrets[] | \"$env \(.name) \(.updated_at)\""
done
cd workers && npx wrangler secret list --env suggest && npx wrangler secret list --env inbox
```

Pass: no GitHub secret was last updated more than 12 months ago, unless it isn't secret (ids)
or [operations.md](../operations.md#secrets-what-they-are-and-how-to-rotate-them) says why.
Worker secrets don't show a date: rotate `TURNSTILE_SECRET` and `IP_HASH_SALT` at the January
review each year. Rotate following operations.md, and record which ones were rotated.

### 6. Two dashboards (the owner)

1. **Cloudflare:** <https://dash.cloudflare.com/profile/api-tokens>. Pass: only the tokens
   operations.md lists, each with only its listed permissions, none you don't recognise. Delete
   anything unknown, then tell Claude Code.
2. **GitHub:** <https://github.com/settings/security> and
   <https://github.com/settings/tokens>. Pass: two-factor authentication is on, no session you
   don't recognise, and no personal access token you don't use.

### 7. Write it up

Record each step's result, the findings and what was done about them in
`docs/reviews/security-<YYYY>-Q<n>.md`, add a line to the log below, and open a PR.

## Log

| Quarter | Record | Result |
|---|---|---|
| 2026 Q4 | [security-review.md](security-review.md) (T139) and [final checkpoint](../checkpoints/final.md) (T149) | No critical or high findings; one medium fixed |
| 2027 Q1 | [security-2027-Q1.md](security-2027-Q1.md) | No critical, high or medium findings; 3 low (2 fixed, 1 needs an owner setting), 4 info |
