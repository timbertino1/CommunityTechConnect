"""The Security status issue: a daily look at main and the live site (security plan, step 1).

Pull requests already have to pass the dependency audits, but a new advisory against code that
is already on main only showed up when it blocked some unrelated PR. So once a day the security
workflow audits main's locked dependencies at every severity, and checks that the live site
still sends the headers in web/_headers, that www still redirects, and that the suggestion
Worker still refuses what it should. This module turns those results into one pinned issue,
whose description the bot rewrites each day, and a comment whenever the set of problems
changes: new problems mention the owner, a cleared list doesn't.

Two levels. **Needs attention**: anything CI would block (any Python advisory, a high or
critical npm advisory), any live check that fails, or a check that couldn't run. **Notice**: a
low or moderate npm advisory, which CI lets through; reported so it isn't forgotten.

Like the health issue, this is posted on a public repository, and advisory text comes from
outside: package names and advisory ids are shown as code spans, and nothing else from the
reports is quoted.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Literal

from netc.fetch import FetchError
from netc.fetch.probe import ProbeResponse
from netc.github.markdown import code_span
from netc.pipeline.timeutil import format_central

SECURITY_TITLE: Final = "Security status"
MARKER: Final = "netc-security"
QUARTERLY: Final = "docs/reviews/quarterly-security.md"
HEADERS_FILE: Final = "web/_headers"
MAX_LISTED: Final = 40
URGENT_NPM: Final = frozenset({"high", "critical"})
NPM_ORDER: Final = ("critical", "high", "moderate", "low", "info")
FOREIGN_ORIGIN: Final = "https://example.invalid"
PROBE_BODY: Final = {"url": "https://example.org/"}
_ADVISORY: Final = re.compile(
    r"\b(GHSA(?:-[23456789cfghjmpqrvwx]{4}){3}|PYSEC-\d{4}-\d+|CVE-\d{4}-\d+)\b"
)
_KEY_UNSAFE: Final = re.compile(r"[^A-Za-z0-9._:/@+=-]")
_MARKER_LINE: Final = re.compile(rf"<!-- {MARKER}: ?([^>]*?) ?-->")

Level = Literal["urgent", "notice"]
Probe = Callable[..., ProbeResponse]


@dataclass(frozen=True)
class Finding:
    key: str
    """Stable across days for the same problem; the comment marker lists these."""
    level: Level
    text: str


@dataclass(frozen=True)
class Row:
    """One line of a results table."""

    name: str
    result: str
    level: Level | None = None
    """None means it passed."""


@dataclass
class Section:
    rows: list[Row] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)


@dataclass(frozen=True)
class SecurityStatus:
    body: str
    findings: tuple[Finding, ...]

    @property
    def urgent(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "urgent"]

    @property
    def notices(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "notice"]


def safe_key(text: str) -> str:
    return _KEY_UNSAFE.sub("_", text)[:120]


# ------------------------------------------------------------------ dependency audits


def pip_audit_section(label: str, report: str | None) -> Section:
    """pip-audit's JSON report (``-f json``). Any advisory needs attention: CI blocks them all."""
    section = Section()
    data = _json(report)
    deps = data.get("dependencies") if isinstance(data, dict) else None
    if not isinstance(deps, list):
        return _did_not_run(section, label, "pip-audit")
    count = 0
    for dep in deps:
        if not isinstance(dep, dict):
            continue
        name, version = str(dep.get("name", "?")), str(dep.get("version", "?"))
        for vuln in dep.get("vulns") or []:
            if not isinstance(vuln, dict):
                continue
            count += 1
            ids = _advisory_ids([vuln.get("id"), *(vuln.get("aliases") or [])])
            fixes = [str(v) for v in vuln.get("fix_versions") or [] if isinstance(v, str)]
            fix = f"fixed in {code_span(', '.join(fixes))}" if fixes else "no fixed version yet"
            first = ids[0] if ids else "unknown"
            section.findings.append(
                Finding(
                    safe_key(f"py:{label}:{name}:{first}"),
                    "urgent",
                    f"{code_span(name)} {code_span(version)} in {label}: {_ids_text(ids)}, {fix}.",
                )
            )
    result = "✅ no known advisories" if count == 0 else f"🔴 {_plural(count, 'advisory')}"
    section.rows.append(Row(label, result, "urgent" if count else None))
    return section


def npm_audit_section(label: str, report: str | None) -> Section:
    """``npm audit --json`` (report version 2). High and critical need attention; the rest are
    notices. Only packages with an advisory of their own are listed: npm also lists every
    package that depends on one, which says nothing new."""
    section = Section()
    data = _json(report)
    vulns = data.get("vulnerabilities") if isinstance(data, dict) else None
    if not isinstance(vulns, dict) or "error" in data:
        return _did_not_run(section, label, "npm audit")
    counts: dict[str, int] = {}
    for name, entry in sorted(vulns.items()):
        if not isinstance(entry, dict):
            continue
        own = [v for v in entry.get("via") or [] if isinstance(v, dict)]
        if not own:
            continue
        severity = str(entry.get("severity", "info")).lower()
        severity = severity if severity in NPM_ORDER else "info"
        counts[severity] = counts.get(severity, 0) + 1
        ids = _advisory_ids(str(v.get("url", "")) for v in own)
        fix = "a fix is available" if entry.get("fixAvailable") else "no fix available yet"
        affected = entry.get("range")
        within = f", affected {code_span(str(affected))}" if affected else ""
        section.findings.append(
            Finding(
                safe_key(f"npm:{label}:{name}:{ids[0] if ids else severity}"),
                "urgent" if severity in URGENT_NPM else "notice",
                f"{code_span(str(name))} in {label}: {severity}, {_ids_text(ids)}{within}; {fix}.",
            )
        )
    if not counts:
        section.rows.append(Row(label, "✅ no known advisories"))
        return section
    worst: Level = "urgent" if any(s in URGENT_NPM for s in counts) else "notice"
    parts = ", ".join(f"{counts[s]} {s}" for s in NPM_ORDER if s in counts)
    section.rows.append(Row(label, f"{'🔴' if worst == 'urgent' else '🟡'} {parts}", worst))
    return section


def _did_not_run(section: Section, label: str, tool: str) -> Section:
    section.rows.append(Row(label, f"🔴 {tool} didn't produce a report", "urgent"))
    section.findings.append(
        Finding(
            safe_key(f"check:{label}"),
            "urgent",
            f"The {tool} check for {label} didn't produce a report, so its packages weren't "
            "checked today. See the workflow run's log.",
        )
    )
    return section


def _json(report: str | None) -> Any:
    if not report or not report.strip():
        return None
    try:
        return json.loads(report)
    except ValueError:
        return None


def _advisory_ids(values: Iterable[object]) -> list[str]:
    ids: list[str] = []
    for value in values:
        for match in _ADVISORY.findall(str(value or "")):
            if match not in ids:
                ids.append(match)
    return ids


def _ids_text(ids: list[str]) -> str:
    return ", ".join(code_span(i) for i in ids[:3]) if ids else "an advisory without an id"


# ------------------------------------------------------------------ live checks


def read_headers_file(text: str, path: str = "/*") -> dict[str, str]:
    """The headers Cloudflare Pages sets for ``path`` in a ``_headers`` file, by lower-case
    name. Lines starting with ``!`` (removals) are ignored."""
    current: str | None = None
    found: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            current = line.strip()
            continue
        if current != path or line.strip().startswith("!"):
            continue
        name, sep, value = line.strip().partition(":")
        if sep:
            found[name.strip().lower()] = value.strip()
    return found


def live_section(
    probe: Probe,
    *,
    site: str,
    expected: Mapping[str, str],
    suggest_endpoint: str | None,
    suggest_csp: str | None,
) -> Section:
    """Check the live site against ``expected`` (the /* headers of web/_headers) and the
    suggestion Worker's refusals. A probe that fails to connect is a finding like any other."""
    section = Section()
    home = f"https://{site}/"
    checks: list[tuple[str, str, str, str, Callable[[ProbeResponse], list[str]], dict[str, str]]]
    checks = [
        (
            "headers:/",
            f"Security headers on {code_span('/')}",
            "GET",
            home,
            lambda r: _header_problems(r, expected),
            {},
        )
    ]
    if suggest_endpoint and suggest_csp:
        page = {**expected, "content-security-policy": suggest_csp}
        checks.append(
            (
                "headers:/suggest/",
                f"Security headers on {code_span('/suggest/')}",
                "GET",
                f"https://{site}/suggest/",
                lambda r: _header_problems(r, page),
                {},
            )
        )
    if not site.endswith(".pages.dev"):
        checks.append(
            (
                "www",
                f"{code_span('www.' + site)} redirects to the main address",
                "GET",
                f"https://www.{site}/",
                lambda r: _redirect_problems(r, home),
                {},
            )
        )
    if suggest_endpoint:
        checks += [
            (
                "worker:origin",
                "Suggestion Worker refuses another site's form",
                "POST",
                suggest_endpoint,
                lambda r: _status_problems(r, 403),
                {"origin": FOREIGN_ORIGIN},
            ),
            (
                "worker:turnstile",
                "Suggestion Worker refuses a form without Turnstile",
                "POST",
                suggest_endpoint,
                lambda r: _status_problems(r, 400),
                {"origin": f"https://{site}"},
            ),
        ]
    for key, name, method, url, problems, headers in checks:
        _check(section, key, name, probe, method, url, problems, headers=headers)
    return section


def _check(
    section: Section,
    key: str,
    name: str,
    probe: Probe,
    method: str,
    url: str,
    problems: Callable[[ProbeResponse], list[str]],
    *,
    headers: Mapping[str, str] | None = None,
) -> None:
    try:
        body = PROBE_BODY if method == "POST" else None
        response = probe(method, url, headers=headers, json_body=body)
        found = problems(response)
    except FetchError as exc:
        found = [f"couldn't check it: {code_span(type(exc).__name__)}"]
    if not found:
        section.rows.append(Row(name, "✅ as expected"))
        return
    section.rows.append(Row(name, "🔴 " + "; ".join(found), "urgent"))
    section.findings.append(
        Finding(safe_key(f"live:{key}"), "urgent", f"{name}: " + "; ".join(found) + ".")
    )


def _header_problems(response: ProbeResponse, expected: Mapping[str, str]) -> list[str]:
    if response.status != 200:
        return [f"answered HTTP {response.status}, not 200"]
    problems = []
    for name, want in expected.items():
        values = response.values(name)
        if not values:
            problems.append(f"{code_span(name)} is missing")
        elif len(values) > 1:
            problems.append(f"{code_span(name)} is sent {len(values)} times")
        elif values[0].strip() != want:
            problems.append(f"{code_span(name)} differs from {code_span(HEADERS_FILE)}")
    if response.values("set-cookie"):
        problems.append("it sets a cookie")
    return problems


def _redirect_problems(response: ProbeResponse, target: str) -> list[str]:
    location = response.values("location")
    if response.status != 301:
        return [f"answered HTTP {response.status}, not 301"]
    if location != (target,):
        return ["redirects somewhere else"]
    return []


def _status_problems(response: ProbeResponse, want: int) -> list[str]:
    return [] if response.status == want else [f"answered HTTP {response.status}, not {want}"]


# ------------------------------------------------------------------ the issue


def build_status(
    packages: Iterable[Section], live: Section | None, *, now: datetime
) -> SecurityStatus:
    package_sections = list(packages)
    findings = tuple(f for s in [*package_sections, *([live] if live else [])] for f in s.findings)
    urgent = [f for f in findings if f.level == "urgent"]
    notices = [f for f in findings if f.level == "notice"]
    when = format_central(now, None, all_day=False)
    if urgent:
        n = len(urgent)
        headline = f"🔴 **{n} {'thing needs' if n == 1 else 'things need'} attention.**"
    else:
        headline = "✅ **Nothing needs attention.**"
    if notices:
        headline += f" {_plural(len(notices), 'notice')} below."
    lines = [
        f"## Security status · {when}",
        "",
        headline,
        "",
        "The security bot rewrites this description every day, so edits here are lost. When "
        "the list of problems changes, it adds a comment. What it checks, and the quarterly "
        f"review it supports: `{QUARTERLY}`.",
        "",
        "### Package advisories on main",
        "",
        "| Packages | Result |",
        "|---|---|",
        *(f"| {r.name} | {r.result} |" for s in package_sections for r in s.rows),
        "",
    ]
    if live is not None:
        lines += [
            "### Live site",
            "",
            "| Check | Result |",
            "|---|---|",
            *(f"| {r.name} | {r.result} |" for r in live.rows),
            "",
        ]
    else:
        lines += ["### Live site", "", "Not checked in this run.", ""]
    if urgent:
        lines += ["### Needs attention", "", *_listed(urgent), ""]
    if notices:
        lines += [
            "### Notices",
            "",
            "Low and moderate advisories don't block pull requests. Each is worth a look when "
            "its update arrives; an update that moves one of these packages *backwards* never is.",
            "",
            *_listed(notices),
            "",
        ]
    return SecurityStatus("\n".join(lines).rstrip("\n") + "\n", findings)


def _listed(findings: list[Finding]) -> list[str]:
    items = [f"- {f.text}" for f in findings]
    if len(items) <= MAX_LISTED:
        return items
    return [*items[:MAX_LISTED], f"- …and {len(items) - MAX_LISTED} more"]


def reported_keys(last_comment: str | None) -> frozenset[str]:
    """The keys in the bot's last comment marker; none means nothing was reported."""
    if not last_comment:
        return frozenset()
    found = _MARKER_LINE.findall(last_comment)
    return frozenset(found[-1].split()) if found else frozenset()


def change_comment(status: SecurityStatus, *, owner: str, last_comment: str | None) -> str | None:
    """A comment when today's problems differ from the last one reported, else None. New
    problems mention the owner; when the only change is that something cleared, no one is
    mentioned."""
    current = {f.key: f for f in status.findings}
    before = reported_keys(last_comment)
    if frozenset(current) == before:
        return None
    new = [f for k, f in current.items() if k not in before]
    cleared = sorted(before - frozenset(current))
    lines: list[str] = []
    if new:
        lines += [f"@{owner} the security status changed.", "", "**New:**", "", *_listed(new), ""]
    else:
        lines += ["The security status changed.", ""]
    if cleared:
        lines += ["**Cleared:**", "", *(f"- {code_span(k)}" for k in cleared[:MAX_LISTED]), ""]
    if not current:
        lines += ["✅ Nothing needs attention now.", ""]
    keys = "".join(f" {k}" for k in sorted(current))
    lines.append(f"<!-- {MARKER}:{keys} -->")
    return "\n".join(lines) + "\n"


def _plural(n: int, word: str) -> str:
    if n == 1:
        return f"1 {word}"
    return f"{n} {word[:-1]}ies" if word.endswith("y") else f"{n} {word}s"


def read_report(path: Path | None) -> str | None:
    if path is None or not path.is_file():
        return None
    return path.read_text(encoding="utf-8", errors="replace")
