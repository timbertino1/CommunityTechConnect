#!/usr/bin/env bash
# Create or update the pinned Security status issue (security plan, step 1).
#
# Run from the repository root by security.yml, after the audits have written their JSON
# reports. `netc security-status` writes the description and, when the list of problems has
# changed since the last comment, a comment; this script only talks to GitHub, with the App
# token in GH_TOKEN (issues: write).
#
# Only the bot's own issue and the bot's own comments are read: anyone can open an issue with
# the same title or post a comment with the same marker.
set -euo pipefail

: "${GH_TOKEN:?GH_TOKEN (the GitHub App token) is required}"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}"
: "${BOT_SLUG:?BOT_SLUG (the App slug) is required}"
: "${OWNER:?OWNER (the GitHub login to mention) is required}"
: "${SITE_DOMAIN:?SITE_DOMAIN (the live site) is required}"
: "${REPORTS:?REPORTS (the directory with the audit reports) is required}"
export GH_REPO="$GITHUB_REPOSITORY"

title="Security status"
bot_login="${BOT_SLUG}[bot]"
out="${RUNNER_TEMP:-$(mktemp -d)}/security-status"
rm -rf "$out"
mkdir -p "$out"

number="$(gh api "repos/${GITHUB_REPOSITORY}/issues?state=open&creator=${BOT_SLUG}%5Bbot%5D&per_page=100" \
  --jq "[.[] | select(.pull_request == null and .title == \"${title}\")][0].number // empty")"

: > "$out/last-comment.md"
if [ -n "$number" ]; then
  gh api --paginate "repos/${GITHUB_REPOSITORY}/issues/${number}/comments?per_page=100" \
    --jq ".[] | select(.user.login == \"${bot_login}\" and (.body | contains(\"<!-- netc-security:\"))) | .body | @base64" \
    | tail -n 1 | base64 --decode > "$out/last-comment.md" || : > "$out/last-comment.md"
fi

(cd discovery && uv run netc security-status \
  --out "$out" --owner "$OWNER" --site "$SITE_DOMAIN" \
  --pip-audit "$REPORTS/pip-audit.json" \
  --npm-audit "web=$REPORTS/npm-web.json" \
  --npm-audit "workers=$REPORTS/npm-workers.json" \
  --last-comment "$out/last-comment.md")

if [ -z "$number" ]; then
  url="$(gh issue create --title "$title" --body-file "$out/body.md")"
  number="${url##*/}"
  echo "Opened the security status issue #${number}."
  gh issue pin "$number" || echo "::warning::Couldn't pin issue #${number}; pin it by hand."
else
  gh issue edit "$number" --body-file "$out/body.md" > /dev/null
  echo "Updated the security status issue #${number}."
fi

if [ -f "$out/comment.md" ]; then
  gh issue comment "$number" --body-file "$out/comment.md" > /dev/null
  echo "Posted a change comment on issue #${number}."
fi

cat "$out/body.md" >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
