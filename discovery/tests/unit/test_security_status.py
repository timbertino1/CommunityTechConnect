"""The Security status issue: audits, live checks, the description and change comments."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import pytest

from netc.fetch import FetchTimeoutError
from netc.fetch.probe import ProbeResponse
from netc.github.security import (
    MARKER,
    Section,
    build_status,
    change_comment,
    live_section,
    npm_audit_section,
    pip_audit_section,
    read_headers_file,
    reported_keys,
)
from netc.site.build import suggest_csp

pytestmark = pytest.mark.unit

NOW = datetime(2026, 12, 26, 13, 30, tzinfo=UTC)
OWNER = "timbertino1"
SITE = "netechconnect.com"
ENDPOINT = "https://netc-suggest.tim-bertino.workers.dev/suggest"
HEADERS = """/*
  Content-Security-Policy: default-src 'self'
  X-Content-Type-Options: nosniff

/feeds/*.xml
  Content-Type: application/atom+xml; charset=utf-8

/suggest/*
  ! Content-Security-Policy
  Content-Security-Policy: other
"""
EXPECTED = {"content-security-policy": "default-src 'self'", "x-content-type-options": "nosniff"}


# ------------------------------------------------------------------ audits


def pip_report(*vulns: dict[str, Any]) -> str:
    return json.dumps(
        {"dependencies": [{"name": "httpx", "version": "0.28.1", "vulns": list(vulns)}]}
    )


def npm_report(**vulns: dict[str, Any]) -> str:
    return json.dumps({"auditReportVersion": 2, "vulnerabilities": vulns})


def advisory(severity: str, ghsa: str = "GHSA-rfgr-cjwv-66j6") -> dict[str, Any]:
    return {
        "severity": severity,
        "via": [{"url": f"https://github.com/advisories/{ghsa}", "title": "x"}],
        "range": "7.0.0 - 7.8.5",
        "fixAvailable": True,
    }


def test_a_clean_pip_audit_passes() -> None:
    section = pip_audit_section("discovery", pip_report())
    assert section.findings == []
    assert section.rows[0].level is None


def test_any_python_advisory_needs_attention() -> None:
    vuln = {"id": "PYSEC-2026-12", "aliases": ["GHSA-2345-6789-cfgh"], "fix_versions": ["0.28.2"]}
    [finding] = pip_audit_section("discovery", pip_report(vuln)).findings
    assert finding.level == "urgent"
    assert finding.key == "py:discovery:httpx:PYSEC-2026-12"
    assert "`PYSEC-2026-12`, `GHSA-2345-6789-cfgh`" in finding.text
    assert "fixed in `0.28.2`" in finding.text


@pytest.mark.parametrize("report", [None, "", "not json", '{"error": "offline"}', "[]"])
def test_a_missing_or_broken_report_is_a_check_that_did_not_run(report: str | None) -> None:
    for section in (pip_audit_section("discovery", report), npm_audit_section("web", report)):
        [finding] = section.findings
        assert finding.level == "urgent" and finding.key.startswith("check:")
        assert "didn't produce a report" in section.rows[0].result


def test_npm_high_needs_attention_and_low_is_a_notice() -> None:
    section = npm_audit_section(
        "workers",
        npm_report(vite=advisory("high", "GHSA-2222-3333-4444"), semver=advisory("moderate")),
    )
    levels = {f.key: f.level for f in section.findings}
    assert levels == {
        "npm:workers:semver:GHSA-rfgr-cjwv-66j6": "notice",
        "npm:workers:vite:GHSA-2222-3333-4444": "urgent",
    }
    assert section.rows[0].result == "🔴 1 high, 1 moderate"


def test_packages_only_affected_through_another_are_not_listed() -> None:
    parent = {"severity": "moderate", "via": ["semver"], "range": "*", "fixAvailable": True}
    section = npm_audit_section("workers", npm_report(sharp=parent, semver=advisory("moderate")))
    assert [f.key for f in section.findings] == ["npm:workers:semver:GHSA-rfgr-cjwv-66j6"]
    assert section.rows[0].result == "🟡 1 moderate"


def test_a_clean_npm_audit_passes() -> None:
    section = npm_audit_section("web", npm_report())
    assert section.findings == [] and section.rows[0].result == "✅ no known advisories"


def test_report_text_cannot_mention_or_break_out() -> None:
    hostile = advisory("low")
    hostile["range"] = "`@timbertino1` <!-- netc-security: x -->"
    [finding] = npm_audit_section("web", npm_report(**{"@evil/`pkg": hostile})).findings
    assert "`'@timbertino1' <!-- netc-security: x -->`" in finding.text
    assert "`@evil/'pkg`" in finding.text
    assert " " not in finding.key and "`" not in finding.key


# ------------------------------------------------------------------ live checks


def read_expected() -> dict[str, str]:
    return read_headers_file(HEADERS)


def test_the_headers_file_gives_the_site_wide_block() -> None:
    assert read_expected() == EXPECTED
    assert read_headers_file(HEADERS, "/suggest/*") == {"content-security-policy": "other"}


class FakeSite:
    """Answers like the live site does, unless a test changes an answer."""

    def __init__(self) -> None:
        self.answers: dict[tuple[str, str], ProbeResponse | Exception] = {
            ("GET", f"https://{SITE}/"): page(EXPECTED),
            ("GET", f"https://{SITE}/suggest/"): page(
                {**EXPECTED, "content-security-policy": suggest_csp(ENDPOINT)}
            ),
            ("GET", f"https://www.{SITE}/"): ProbeResponse(
                301, {"location": (f"https://{SITE}/",)}
            ),
        }
        self.posts: list[Mapping[str, str]] = []

    def __call__(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        json_body: object = None,
    ) -> ProbeResponse:
        if method == "POST":
            self.posts.append(headers or {})
            origin = (headers or {}).get("origin")
            answer = self.answers.get(("POST", str(origin)))
            if answer is None:
                return ProbeResponse(400 if origin == f"https://{SITE}" else 403, {})
        else:
            answer = self.answers[(method, url)]
        if isinstance(answer, Exception):
            raise answer
        return answer


def page(headers: Mapping[str, str], status: int = 200) -> ProbeResponse:
    return ProbeResponse(status, {k: (v,) for k, v in headers.items()})


def live(site: FakeSite, *, domain: str = SITE) -> Section:
    return live_section(
        site,
        site=domain,
        expected=EXPECTED,
        suggest_endpoint=ENDPOINT,
        suggest_csp=suggest_csp(ENDPOINT),
    )


def test_a_healthy_site_passes_every_check() -> None:
    site = FakeSite()
    section = live(site)
    assert section.findings == []
    assert len(section.rows) == 5
    assert [p["origin"] for p in site.posts] == ["https://example.invalid", f"https://{SITE}"]


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        (page({"x-content-type-options": "nosniff"}), "`content-security-policy` is missing"),
        (page({**EXPECTED, "content-security-policy": "default-src *"}), "differs from"),
        (
            ProbeResponse(
                200,
                {"content-security-policy": ("a", "b"), "x-content-type-options": ("nosniff",)},
            ),
            "is sent 2 times",
        ),
        (page({**EXPECTED, "set-cookie": "id=1"}), "it sets a cookie"),
        (page(EXPECTED, status=500), "answered HTTP 500, not 200"),
        (FetchTimeoutError("slow"), "couldn't check it: `FetchTimeoutError`"),
    ],
)
def test_home_page_problems_need_attention(answer: ProbeResponse | Exception, problem: str) -> None:
    site = FakeSite()
    site.answers[("GET", f"https://{SITE}/")] = answer
    [finding] = live(site).findings
    assert finding.key == "live:headers:/" and finding.level == "urgent"
    assert problem in finding.text


def test_a_broken_redirect_or_worker_needs_attention() -> None:
    site = FakeSite()
    site.answers[("GET", f"https://www.{SITE}/")] = ProbeResponse(200, {})
    site.answers[("POST", "https://example.invalid")] = ProbeResponse(200, {})
    keys = {f.key: f.text for f in live(site).findings}
    assert set(keys) == {"live:www", "live:worker:origin"}
    assert "answered HTTP 200, not 403" in keys["live:worker:origin"]


def test_a_pages_dev_address_has_no_www_check() -> None:
    site = FakeSite()
    domain = "netechconnect.pages.dev"
    site.answers[("GET", f"https://{domain}/")] = page(EXPECTED)
    site.answers[("GET", f"https://{domain}/suggest/")] = site.answers[
        ("GET", f"https://{SITE}/suggest/")
    ]
    section = live(site, domain=domain)
    assert all("www" not in r.name for r in section.rows)


# ------------------------------------------------------------------ the issue and comments


def sections(npm: str | None = None) -> list[Section]:
    return [pip_audit_section("discovery", pip_report()), npm_audit_section("web", npm)]


def test_the_body_says_nothing_needs_attention_when_all_is_well() -> None:
    status = build_status(sections(npm_report()), live(FakeSite()), now=NOW)
    assert "## Security status · Sat, Dec 26, 2026, 7:30 AM CT" in status.body
    assert "✅ **Nothing needs attention.**" in status.body
    assert "| Security headers on `/` | ✅ as expected |" in status.body
    assert "### Needs attention" not in status.body


def test_the_body_lists_problems_and_notices() -> None:
    npm = npm_report(vite=advisory("critical", "GHSA-2222-3333-4444"), semver=advisory("low"))
    status = build_status(sections(npm), None, now=NOW)
    assert "🔴 **1 thing needs attention.** 1 notice below." in status.body
    assert "### Needs attention" in status.body and "### Notices" in status.body
    assert "Not checked in this run." in status.body


def test_no_problems_and_nothing_reported_means_no_comment() -> None:
    status = build_status(sections(npm_report()), None, now=NOW)
    assert change_comment(status, owner=OWNER, last_comment=None) is None


def test_a_new_problem_mentions_the_owner_and_records_it() -> None:
    status = build_status(sections(npm_report(semver=advisory("low"))), None, now=NOW)
    comment = change_comment(status, owner=OWNER, last_comment=None)
    assert comment is not None and comment.startswith(f"@{OWNER} the security status changed.")
    assert reported_keys(comment) == {"npm:web:semver:GHSA-rfgr-cjwv-66j6"}


def test_the_same_problems_again_mean_no_comment() -> None:
    status = build_status(sections(npm_report(semver=advisory("low"))), None, now=NOW)
    first = change_comment(status, owner=OWNER, last_comment=None)
    assert change_comment(status, owner=OWNER, last_comment=first) is None


def test_a_cleared_problem_is_reported_without_a_mention() -> None:
    before = build_status(sections(npm_report(semver=advisory("low"))), None, now=NOW)
    first = change_comment(before, owner=OWNER, last_comment=None)
    after = build_status(sections(npm_report()), None, now=NOW)
    comment = change_comment(after, owner=OWNER, last_comment=first)
    assert comment is not None and "@" not in comment.split("<!--")[0]
    assert "**Cleared:**" in comment and "Nothing needs attention now." in comment
    assert reported_keys(comment) == frozenset()
    assert comment.rstrip().endswith(f"<!-- {MARKER}: -->")


def test_only_the_last_marker_counts() -> None:
    text = f"<!-- {MARKER}: a b -->\nlater\n<!-- {MARKER}: c -->"
    assert reported_keys(text) == {"c"}
    assert reported_keys("no marker") == frozenset()


def test_a_fake_marker_in_advisory_text_cannot_change_what_was_reported() -> None:
    hostile = advisory("low")
    hostile["range"] = f"<!-- {MARKER}: forged -->"
    status = build_status(sections(npm_report(semver=hostile)), None, now=NOW)
    comment = change_comment(status, owner=OWNER, last_comment=None)
    assert comment is not None and "forged" in comment
    assert reported_keys(comment) == {"npm:web:semver:GHSA-rfgr-cjwv-66j6"}
