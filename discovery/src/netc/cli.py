"""The `netc` command line."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

from netc.connectors import default_connectors
from netc.fetch import FixtureHttp, SafeHttp
from netc.fetch.api import SafeApi
from netc.fetch.probe import LiveProbe
from netc.finders.config import load_config
from netc.github.health import LastAlert, alert_comment, build_health
from netc.github.markdown import code_span, plain_name
from netc.github.review_pr import build_review_pr, has_ticks, read_decisions
from netc.github.security import (
    Section,
    build_status,
    change_comment,
    live_section,
    npm_audit_section,
    pip_audit_section,
    read_headers_file,
    read_report,
)
from netc.inbox.kv import InboxError, KvInbox
from netc.models import SourceStatus
from netc.pipeline.ai import Ai, AiCache, OpenAiClient, recent_failures
from netc.pipeline.discover_events import discover_events
from netc.pipeline.discover_sources import discover_sources
from netc.pipeline.review import ApplyResult, apply_decisions, check_review_merge
from netc.pipeline.run_report import render_markdown
from netc.pipeline.sources_report import render_sources_markdown
from netc.pipeline.validate import validate_data
from netc.search.base import BudgetedSearch, SearchError
from netc.search.offline import FixtureSearch
from netc.search.tavily import TavilyProvider
from netc.site.build import SUGGEST_ENDPOINT, BuildError, build_site, suggest_csp
from netc.storage import DataStore, StorageError


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="netc", description="NETechConnect discovery pipeline and site generator."
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    sources = commands.add_parser(
        "discover-sources",
        help="Find and evaluate new groups and event sources (weekly).",
        description=(
            "Run the finders (web search, links on known pages, news feeds, gap checks), "
            "resolve mentions, evaluate candidates, and add relevant ones as probationary "
            "sources. Search needs SEARCH_API_KEY and the AI needs OPENAI_API_KEY; without "
            "them those steps are skipped."
        ),
    )
    sources.add_argument("--data-dir", type=Path, default=Path("data"), help="data directory")
    sources.add_argument(
        "--offline", action="store_true", help="read pages from --fixtures instead of the web"
    )
    sources.add_argument("--fixtures", type=Path, help="directory with index.json (offline)")
    sources.add_argument(
        "--search-fixtures", type=Path, help="offline: index of recorded search results"
    )
    sources.add_argument(
        "--news-feed",
        action="append",
        dest="news_feeds",
        metavar="URL",
        help="offline: read this news feed instead of finders/config.yaml's (repeatable)",
    )
    sources.add_argument("--dry-run", action="store_true", help="report without writing data/")
    sources.add_argument("--report", type=Path, help="also write a Markdown report here")
    sources.add_argument(
        "--settings-report",
        type=Path,
        help="write which of its settings were set (names and true/false only) as JSON",
    )
    sources.add_argument("--now", type=_utc_datetime, help="run as if it were this UTC time")
    discover = commands.add_parser(
        "discover-events",
        help="Collect events from known sources and update data/.",
        description="Collect events from known sources and update data/.",
    )
    discover.add_argument("--data-dir", type=Path, default=Path("data"), help="data directory")
    discover.add_argument(
        "--offline", action="store_true", help="read pages from --fixtures instead of the web"
    )
    discover.add_argument("--fixtures", type=Path, help="directory with index.json (offline)")
    discover.add_argument("--dry-run", action="store_true", help="report without writing data/")
    discover.add_argument("--force", action="store_true", help="read sources even if not due")
    discover.add_argument(
        "--report", type=Path, help="also write a Markdown run report to this file"
    )
    discover.add_argument(
        "--settings-report",
        type=Path,
        help="write which of its settings were set (names and true/false only) as JSON",
    )
    discover.add_argument(
        "--now", type=_utc_datetime, help="run as if it were this UTC time (ISO 8601)"
    )
    site = commands.add_parser(
        "build-site",
        help="Build the static site from data/.",
        description="Build the static site from data/.",
    )
    site.add_argument("--data", type=Path, default=Path("data"), help="data directory")
    site.add_argument("--out", type=Path, default=Path("dist"), help="output directory")
    site.add_argument("--web", type=Path, default=Path("web"), help="web assets directory")
    site.add_argument("--now", type=_utc_datetime, help="build as if it were this UTC time")
    site.add_argument(
        "--suggest-endpoint",
        help=(
            "the suggestion Worker's /suggest URL (default: the one in netc.site.build; "
            "an empty value leaves the form out)"
        ),
    )
    review = commands.add_parser(
        "review-pr",
        help="Write the review PR's title, description and data/review/open.json.",
        description=(
            "Write the review PR for every pending item: OUT/title.txt, OUT/body.md and "
            "data/review/open.json. OUT/status says ready, none (nothing pending) or kept "
            "(the open PR already has ticked boxes, so it is left alone)."
        ),
    )
    review.add_argument("--data-dir", type=Path, default=Path("data"), help="data directory")
    review.add_argument("--out", type=Path, required=True, help="directory for the PR files")
    review.add_argument("--current-body", type=Path, help="description of the open review PR")
    review.add_argument("--now", type=_utc_datetime, help="run as if it were this UTC time")
    apply = commands.add_parser(
        "apply-review",
        help="Apply decisions from a merged review pull request.",
        description=(
            "Apply the ticks in a merged review PR, after checking the GitHub API responses "
            "show it is the bot's review PR merged by an admin as exactly --commit."
        ),
    )
    apply.add_argument("--data-dir", type=Path, default=Path("data"), help="data directory")
    apply.add_argument("--commit", required=True, help="the pushed commit (github.sha)")
    apply.add_argument("--pr", type=Path, required=True, help="GET /pulls/{number} response")
    apply.add_argument(
        "--permission", type=Path, required=True, help="collaborator permission response"
    )
    apply.add_argument(
        "--edits", type=Path, required=True, help="GraphQL response with lastEditedAt"
    )
    apply.add_argument("--bot-login", required=True, help="the App's login, e.g. name[bot]")
    apply.add_argument("--report", type=Path, help="write a Markdown summary to this file")
    apply.add_argument("--now", type=_utc_datetime, help="run as if it were this UTC time")
    health = commands.add_parser(
        "health-issue",
        help="Write the Discovery health issue's description and any alert comment.",
        description=(
            "Write OUT/body.md (the Discovery health issue's description) and, when something "
            "needs the owner and they haven't been told recently, OUT/comment.md."
        ),
    )
    health.add_argument("--data-dir", type=Path, default=Path("data"), help="data directory")
    health.add_argument("--out", type=Path, required=True, help="directory for the issue files")
    health.add_argument("--owner", required=True, help="GitHub login to mention in alerts")
    health.add_argument(
        "--previous-status", type=Path, help="main's state/source_status.json from before the run"
    )
    health.add_argument(
        "--last-alert", type=Path, help='the last alert comment as {"created_at", "body"} JSON'
    )
    health.add_argument(
        "--workflows",
        type=Path,
        help="JSON of the scheduled workflows' states from the GitHub API (T145)",
    )
    health.add_argument("--settings", type=Path, help="the discover step's --settings-report JSON")
    health.add_argument(
        "--failed-step",
        type=_step_name,
        help="the workflow step this run stopped at; data-dir should then hold main's data",
    )
    health.add_argument("--now", type=_utc_datetime, help="run as if it were this UTC time")
    security = commands.add_parser(
        "security-status",
        help="Write the Security status issue's description and any change comment.",
        description=(
            "Read main's dependency audit reports, check the live site and the suggestion "
            "Worker, and write OUT/body.md (the Security status issue's description) and, when "
            "the problems differ from the last ones reported, OUT/comment.md."
        ),
    )
    security.add_argument("--out", type=Path, required=True, help="directory for the issue files")
    security.add_argument("--owner", required=True, help="GitHub login to mention")
    security.add_argument("--site", required=True, help="the live site's domain")
    security.add_argument(
        "--pip-audit", type=Path, required=True, help="pip-audit JSON report for discovery/"
    )
    security.add_argument(
        "--npm-audit",
        action="append",
        default=[],
        metavar="LABEL=PATH",
        help="an npm audit JSON report, e.g. web=web.json (repeatable)",
    )
    security.add_argument(
        "--headers", type=Path, default=Path("../web/_headers"), help="the site's _headers file"
    )
    security.add_argument(
        "--last-comment", type=Path, help="the bot's last status comment body (a text file)"
    )
    security.add_argument("--no-live", action="store_true", help="skip the live site checks")
    security.add_argument("--now", type=_utc_datetime, help="run as if it were this UTC time")
    validate = commands.add_parser(
        "validate-data",
        help="Check every file in data/ against its schema and the data rules.",
        description="Check every file in data/ against its schema and the data rules.",
    )
    validate.add_argument(
        "--data-dir", type=Path, default=Path("data"), help="data directory (default: ./data)"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "validate-data":
        return _validate(args.data_dir)
    if args.command == "discover-events":
        return _discover(args)
    if args.command == "build-site":
        return _build_site(args)
    if args.command == "review-pr":
        return _review_pr(args)
    if args.command == "apply-review":
        return _apply_review(args)
    if args.command == "health-issue":
        return _health_issue(args)
    if args.command == "discover-sources":
        return _discover_sources(args)
    if args.command == "security-status":
        return _security_status(args)
    print(f"netc {args.command}: not implemented yet", file=sys.stderr)
    return 2


EVENTS_SETTINGS: Final = ("OPENAI_API_KEY", "EVENTBRITE_TOKEN")
SOURCES_SETTINGS: Final = (
    "SEARCH_API_KEY",
    "OPENAI_API_KEY",
    "EVENTBRITE_TOKEN",
    "CLOUDFLARE_ACCOUNT_ID",
    "CLOUDFLARE_KV_TOKEN",
    "SUGGESTIONS_KV_ID",
    "NEWSLETTERS_KV_ID",
)


def _write_settings(path: Path | None, names: Sequence[str]) -> None:
    """Which settings this step had, for the health issue (security plan step 5). Only each
    name and whether it was non-empty: never a value."""
    if path is None:
        return
    present = {name: bool(os.environ.get(name, "").strip()) for name in names}
    path.write_bytes((json.dumps(present, indent=2) + "\n").encode("utf-8"))


def _discover_sources(args: argparse.Namespace) -> int:
    _write_settings(args.settings_report, SOURCES_SETTINGS)
    now: datetime = args.now or datetime.now(UTC)
    store = DataStore(args.data_dir)
    connectors = default_connectors(lambda: now)
    config = load_config()
    try:
        usage = store.read_search_usage(now=now)
        if args.offline:
            if args.fixtures is None:
                print("netc discover-sources: --offline needs --fixtures DIR", file=sys.stderr)
                return 2
            provider = FixtureSearch(args.search_fixtures) if args.search_fixtures else None
            search = BudgetedSearch(provider, usage, now=now) if provider else None
            report = discover_sources(
                store, FixtureHttp(args.fixtures), connectors, now=now, search=search,
                news_feeds=args.news_feeds or config.news_feeds, dry_run=args.dry_run,
            )  # fmt: skip
        else:
            domain = os.environ.get("NETC_SITE_DOMAIN", "netechconnect.example")
            client = OpenAiClient.from_env()
            ai = Ai(client, AiCache(args.data_dir / "cache" / "ai", now=now), now=now)
            api = SafeApi(site_domain=domain)
            try:
                tavily: TavilyProvider | None = TavilyProvider.from_env(api)
            except SearchError:
                tavily = None
            search = BudgetedSearch(tavily, usage, now=now) if tavily else None
            try:
                inbox: KvInbox | None = KvInbox.from_env(api)
            except InboxError:
                inbox = None
            try:
                suggestions: KvInbox | None = KvInbox.suggestions_from_env(api)
            except InboxError:
                suggestions = None
            with SafeHttp(site_domain=domain) as http:
                report = discover_sources(
                    store, http, connectors, now=now, search=search,
                    ai=ai if client is not None else None, news_feeds=config.news_feeds,
                    inbox=inbox, suggestions=suggestions, dry_run=args.dry_run,
                )  # fmt: skip
            api.close()
    except (StorageError, RuntimeError) as exc:
        print(f"netc discover-sources: {exc}", file=sys.stderr)
        return 1
    found = sum(report.found.values())
    print(
        f"New candidates: {found}. Added on probation: {len(report.added)}. "
        f"New mentions: {report.new_mentions}."
        + ("" if report.written else " (dry run: nothing written)")
    )
    if args.report is not None:
        args.report.write_bytes(render_sources_markdown(report).encode("utf-8"))
    return 0


def _utc_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError("--now needs a time zone, e.g. 2026-10-18T12:00:00Z")
    return parsed.astimezone(UTC)


def _discover(args: argparse.Namespace) -> int:
    _write_settings(args.settings_report, EVENTS_SETTINGS)
    now: datetime = args.now or datetime.now(UTC)
    store = DataStore(args.data_dir)
    connectors = default_connectors(lambda: now)
    try:
        if args.offline:
            if args.fixtures is None:
                print("netc discover-events: --offline needs --fixtures DIR", file=sys.stderr)
                return 2
            report = discover_events(
                store, FixtureHttp(args.fixtures), connectors, now=now,
                dry_run=args.dry_run, force=args.force,
            )  # fmt: skip
        else:
            domain = os.environ.get("NETC_SITE_DOMAIN", "netechconnect.example")
            # The AI is on only for live runs with a key; offline replays never call it.
            client = OpenAiClient.from_env()
            ai = Ai(client, AiCache(args.data_dir / "cache" / "ai", now=now), now=now)
            with SafeHttp(site_domain=domain) as http:
                report = discover_events(
                    store, http, connectors, now=now, dry_run=args.dry_run, force=args.force,
                    ai=ai if client is not None else None,
                )  # fmt: skip
    except (StorageError, RuntimeError) as exc:
        print(f"netc discover-events: {exc}", file=sys.stderr)
        return 1
    listings = ", ".join(f"{k} {v}" for k, v in sorted(report.listings.items())) or "none"
    print(
        f"Sources: {report.sources}. Listings: {listings}. "
        f"Events stored: {report.events_total}. New review items: {report.new_reviews}. "
        f"Expired review items: {report.expired_reviews}."
        + ("" if report.written else " (dry run: nothing written)")
    )
    if args.report is not None:
        args.report.write_bytes(render_markdown(report).encode("utf-8"))
    return 0


def _build_site(args: argparse.Namespace) -> int:
    now: datetime = args.now or datetime.now(UTC)
    domain = os.environ.get("NETC_SITE_DOMAIN", "netechconnect.example")
    try:
        extra = {} if args.suggest_endpoint is None else {"suggest_endpoint": args.suggest_endpoint}
        report = build_site(args.data, args.out, args.web, now=now, site_domain=domain, **extra)
    except (StorageError, BuildError) as exc:
        print(f"netc build-site: {exc}", file=sys.stderr)
        return 1
    print(
        f"Built {report.pages} pages into {args.out}; "
        f"{report.events_listed} upcoming events listed."
    )
    return 0


def _review_pr(args: argparse.Namespace) -> int:
    now: datetime = args.now or datetime.now(UTC)
    args.out.mkdir(parents=True, exist_ok=True)
    status = args.out / "status"
    if args.current_body is not None and has_ticks(args.current_body.read_text(encoding="utf-8")):
        status.write_bytes(b"kept\n")
        print("The open review PR already has ticked boxes; leaving it as it is.")
        return 0
    store = DataStore(args.data_dir)
    try:
        areas = store.read_areas()
        pr = build_review_pr(
            store.read_review_queue(),
            store.read_events(),
            store.read_sources(),
            categories={c.id: c.label for c in store.read_categories()},
            areas={a.id: a.label for a in areas.areas} if areas else {},
            now=now,
        )
    except StorageError as exc:
        print(f"netc review-pr: {exc}", file=sys.stderr)
        return 1
    if pr is None:
        status.write_bytes(b"none\n")
        print("Nothing is waiting for review.")
        return 0
    store.write_review_open(pr.review_ids)
    (args.out / "title.txt").write_bytes(pr.title.encode("utf-8") + b"\n")
    (args.out / "body.md").write_bytes(pr.body.encode("utf-8"))
    status.write_bytes(b"ready\n")
    more = f"; {pr.waiting} more wait for the next PR" if pr.waiting else ""
    print(f"{pr.title}{more}.")
    return 0


def _apply_review(args: argparse.Namespace) -> int:
    now: datetime = args.now or datetime.now(UTC)
    try:
        pr = json.loads(args.pr.read_text(encoding="utf-8"))
        permission = json.loads(args.permission.read_text(encoding="utf-8"))
        edits = json.loads(args.edits.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"netc apply-review: unreadable input: {exc}", file=sys.stderr)
        return 1
    if not all(isinstance(x, dict) for x in (pr, permission, edits)):
        print("netc apply-review: the GitHub responses must be JSON objects", file=sys.stderr)
        return 1
    check = check_review_merge(pr, permission, edits, commit=args.commit, bot_login=args.bot_login)
    if not check.ok or check.number is None:
        print(f"netc apply-review: not applied: {check.reason}", file=sys.stderr)
        return 1
    body = pr.get("body")
    store = DataStore(args.data_dir)
    try:
        result = apply_decisions(
            store,
            pr_number=check.number,
            decisions=read_decisions(body if isinstance(body, str) else ""),
            open_ids=store.read_review_open(),
            now=now,
        )
    except StorageError as exc:
        print(f"netc apply-review: {exc}", file=sys.stderr)
        return 1
    summary = _apply_summary(result)
    print(summary.splitlines()[2])
    if args.report is not None:
        args.report.write_bytes(summary.encode("utf-8"))
    return 0


def _apply_summary(result: ApplyResult) -> str:
    lines = [
        f"## Decisions from review PR #{result.pr_number}",
        "",
        f"{len(result.approved)} approved, {len(result.rejected)} rejected, "
        f"{result.still_pending} left waiting for the next review PR.",
    ]
    decided = (("Approved (published)", result.approved),
               ("Rejected (kept off the site)", result.rejected))  # fmt: skip
    for heading, items in decided:
        if items:
            lines += ["", f"### {heading}", ""]
            lines += [f"- {code_span(result.titles.get(i.id, i.ref))} `{i.id}`" for i in items]
    changed = (("Promoted to trusted", result.promoted),
               ("Paused (more rejected than approved)", result.paused))  # fmt: skip
    for heading, sources in changed:
        if sources:
            lines += ["", f"### {heading}", ""]
            lines += [
                f"- {plain_name(s.name)} ({s.approved_count} approved, {s.rejected_count} rejected)"
                for s in sources
            ]
    if result.ignored:
        lines += [
            "",
            f"Ignored {len(result.ignored)} ticked item(s) that were not in this PR's "
            "snapshot or were already decided.",
        ]
    return "\n".join(lines) + "\n"


def _health_issue(args: argparse.Namespace) -> int:
    now: datetime = args.now or datetime.now(UTC)
    store = DataStore(args.data_dir)
    try:
        health = build_health(
            store.read_sources(),
            store.read_source_status(),
            store.read_events(),
            store.read_review_queue(),
            store.read_mentions(),
            now=now,
            previous_status=_previous_status(args.previous_status),
            ai_spent_usd=_ai_spent(args.data_dir, now),
            candidates=store.read_candidates(),
            workflows=_workflow_states(args.workflows),
            ai_failures=recent_failures(args.data_dir / "cache" / "ai"),
            settings=_settings_report(args.settings),
            failed_step=args.failed_step,
        )
        comment = alert_comment(
            health, owner=args.owner, last=_last_alert(args.last_alert), now=now
        )
    except (StorageError, ValueError) as exc:
        print(f"netc health-issue: {exc}", file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "body.md").write_bytes(health.body.encode("utf-8"))
    alert = args.out / "comment.md"
    alert.unlink(missing_ok=True)
    if comment is not None:
        alert.write_bytes(comment.encode("utf-8"))
    count = len(health.attention)
    needs = "1 thing needs" if count == 1 else f"{count} things need"
    alert_note = "; posting an alert." if comment else "; no alert this time." if count else "."
    print(f"{needs} attention{alert_note}")
    return 0


_STEP_NAME: Final = re.compile(r"[A-Za-z][A-Za-z' ]{0,59}")


def _step_name(value: str) -> str:
    """A workflow step's name, as the workflow passes it: plain words only."""
    if not _STEP_NAME.fullmatch(value):
        raise argparse.ArgumentTypeError(f"not a step name: {value!r}")
    return value


def _ai_spent(data_dir: Path, now: datetime) -> float | None:
    """This month's AI spend, or None if the AI has never been used."""
    cache_dir = data_dir / "cache" / "ai"
    if not any(cache_dir.glob("*.jsonl")):
        return None
    return AiCache(cache_dir, now=now).spent_usd()


def _previous_status(path: Path | None) -> dict[str, SourceStatus] | None:
    """Main's run status from before this run; unreadable means unknown, not an error."""
    if path is None or not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return {str(k): SourceStatus.model_validate(v) for k, v in raw.items()}
    except (OSError, ValueError, AttributeError) as exc:
        print(f"netc health-issue: ignoring --previous-status: {exc}", file=sys.stderr)
        return None


def _settings_report(path: Path | None) -> dict[str, bool] | None:
    """The discover step's settings report; missing or unreadable means it didn't say."""
    if path is None or not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None
    if not isinstance(raw, dict):
        return None
    return {str(k): v for k, v in raw.items() if isinstance(v, bool)}


def _workflow_states(path: Path | None) -> dict[str, str] | None:
    """The scheduled workflows' states, as the script read them; unreadable means unchecked."""
    if path is None or not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"netc health-issue: ignoring --workflows: {exc}", file=sys.stderr)
        return None
    if not isinstance(raw, dict):
        return None
    return {str(k): v for k, v in raw.items() if isinstance(v, str)}


def _last_alert(path: Path | None) -> LastAlert | None:
    """The bot's last alert comment, as the script found it; none (or unreadable) means none."""
    if path is None or not path.is_file() or not path.read_text(encoding="utf-8").strip():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("body"), str):
        raise ValueError("--last-alert must be a JSON object with created_at and body")
    try:
        posted = _utc_datetime(str(raw.get("created_at")))
    except argparse.ArgumentTypeError as exc:
        raise ValueError(f"--last-alert created_at: {exc}") from exc
    return LastAlert(posted, raw["body"])


def _security_status(args: argparse.Namespace) -> int:
    now: datetime = args.now or datetime.now(UTC)
    packages = [pip_audit_section("discovery", read_report(args.pip_audit))]
    for item in args.npm_audit:
        label, sep, path = str(item).partition("=")
        if not sep or not label or not path:
            print(
                f"netc security-status: --npm-audit wants LABEL=PATH, not {item!r}", file=sys.stderr
            )
            return 2
        packages.append(npm_audit_section(label, read_report(Path(path))))
    live: Section | None = None
    if not args.no_live:
        try:
            expected = read_headers_file(args.headers.read_text(encoding="utf-8"))
        except OSError as exc:
            print(f"netc security-status: can't read {args.headers}: {exc}", file=sys.stderr)
            return 1
        endpoint = SUGGEST_ENDPOINT
        hosts = [args.site, f"www.{args.site}"]
        if endpoint:
            hosts.append(urlsplit(endpoint).hostname or "")
        with LiveProbe(hosts, site_domain=args.site) as probe:
            live = live_section(
                probe.request,
                site=args.site,
                expected=expected,
                suggest_endpoint=endpoint,
                suggest_csp=suggest_csp(endpoint) if endpoint else None,
            )
    status = build_status(packages, live, now=now)
    last = read_report(args.last_comment)
    comment = change_comment(status, owner=args.owner, last_comment=last)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "body.md").write_bytes(status.body.encode("utf-8"))
    note = args.out / "comment.md"
    note.unlink(missing_ok=True)
    if comment is not None:
        note.write_bytes(comment.encode("utf-8"))
    print(
        f"{len(status.urgent)} need attention, {len(status.notices)} notices"
        + ("; posting a comment." if comment else "; no change to report.")
    )
    return 0


def _validate(data_dir: Path) -> int:
    report = validate_data(data_dir)
    if report.ok:
        print(f"OK: {report.files_checked} files in {data_dir} are valid.")
        return 0
    for line in report.errors:
        print(line, file=sys.stderr)
    count = len(report.errors)
    print(
        f"validate-data: {count} problem{'s' if count != 1 else ''} in {data_dir}", file=sys.stderr
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
