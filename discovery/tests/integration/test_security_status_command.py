"""`netc security-status`: the files the security status script posts (security plan step 1)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from netc.cli import main

pytestmark = pytest.mark.integration

NOW = "2026-12-26T13:30:00Z"


def reports(root: Path, *, semver: bool) -> list[str]:
    pip = root / "pip.json"
    pip.write_text(json.dumps({"dependencies": [{"name": "httpx", "version": "1", "vulns": []}]}))
    vulns = {}
    if semver:
        vulns["semver"] = {
            "severity": "moderate",
            "via": [{"url": "https://github.com/advisories/GHSA-rfgr-cjwv-66j6"}],
            "range": "7.0.0 - 7.8.5",
            "fixAvailable": True,
        }
    npm = root / "workers.json"
    npm.write_text(json.dumps({"auditReportVersion": 2, "vulnerabilities": vulns}))
    return ["--pip-audit", str(pip), "--npm-audit", f"workers={npm}"]


def run(out: Path, *extra: str) -> int:
    return main(
        ["security-status", "--out", str(out), "--owner", "timbertino1", "--site",
         "netechconnect.com", "--no-live", "--now", NOW, *extra]
    )  # fmt: skip


def test_a_new_notice_writes_the_body_and_a_comment(tmp_path: Path) -> None:
    out = tmp_path / "out"
    assert run(out, *reports(tmp_path, semver=True)) == 0
    body = (out / "body.md").read_text(encoding="utf-8")
    assert "| workers | 🟡 1 moderate |" in body
    comment = (out / "comment.md").read_text(encoding="utf-8")
    assert comment.startswith("@timbertino1 the security status changed.")


def test_the_same_result_again_writes_no_comment(tmp_path: Path) -> None:
    out = tmp_path / "out"
    assert run(out, *reports(tmp_path, semver=True)) == 0
    last = tmp_path / "last.md"
    last.write_bytes((out / "comment.md").read_bytes())
    assert run(out, *reports(tmp_path, semver=True), "--last-comment", str(last)) == 0
    assert not (out / "comment.md").exists()


def test_all_clear_with_nothing_reported_writes_no_comment(tmp_path: Path) -> None:
    out = tmp_path / "out"
    assert run(out, *reports(tmp_path, semver=False)) == 0
    assert "Nothing needs attention" in (out / "body.md").read_text(encoding="utf-8")
    assert not (out / "comment.md").exists()


def test_a_bad_npm_audit_argument_is_refused(tmp_path: Path) -> None:
    pip = reports(tmp_path, semver=False)[:2]
    assert run(tmp_path / "out", *pip, "--npm-audit", "no-equals-sign") == 2
