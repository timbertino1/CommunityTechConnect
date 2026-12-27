"""`netc health-issue`: the files the health issue script posts (T124)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from netc.cli import main
from netc.storage import DataStore
from tests.data_samples import make_status, utc
from tests.review_support import campus_source, held_event, make_review_data, queue_item

pytestmark = pytest.mark.integration

NOW = "2026-10-19T11:00:00Z"


def run(data: Path, out: Path, *extra: str) -> int:
    return main(
        ["health-issue", "--data-dir", str(data), "--out", str(out), "--owner", "timbertino1",
         "--now", NOW, *extra]
    )  # fmt: skip


def failing_store(root: Path) -> DataStore:
    store = make_review_data(root, [], [])
    status = make_status(last_attempt=utc(2026, 10, 19, 11), consecutive_failures=3,
                         last_error="TimeoutError: timed out")  # fmt: skip
    store.write_source_status({"src_campus": status})
    return store


def test_a_healthy_run_writes_the_body_and_no_comment(tmp_path: Path) -> None:
    store = make_review_data(tmp_path / "data", [], [])
    out = tmp_path / "out"
    assert run(store.root, out) == 0
    body = (out / "body.md").read_text(encoding="utf-8")
    assert "| Campus computing | active | probationary | added by the owner |" in body
    assert "Nothing needs attention." in body
    assert not (out / "comment.md").exists()


def test_a_problem_writes_an_alert_comment(tmp_path: Path) -> None:
    store = failing_store(tmp_path / "data")
    out = tmp_path / "out"
    assert run(store.root, out) == 0
    comment = (out / "comment.md").read_text(encoding="utf-8")
    assert comment.startswith("@timbertino1 the discovery bot needs your attention:")
    assert "<!-- netc-health-alert: failing:src_campus -->" in comment


def test_a_recent_alert_suppresses_the_comment(tmp_path: Path) -> None:
    store = failing_store(tmp_path / "data")
    out = tmp_path / "out"
    out.mkdir()
    (out / "comment.md").write_text("stale from an earlier run", encoding="utf-8")
    last = tmp_path / "last.json"
    last.write_text(
        json.dumps({"created_at": "2026-10-19T01:00:00Z",
                    "body": "<!-- netc-health-alert: failing:src_campus -->"}),
        encoding="utf-8",
    )  # fmt: skip
    assert run(store.root, out, "--last-alert", str(last)) == 0
    assert not (out / "comment.md").exists()


def test_an_empty_last_alert_file_means_none(tmp_path: Path) -> None:
    store = failing_store(tmp_path / "data")
    last = tmp_path / "last.json"
    last.write_text("", encoding="utf-8")
    out = tmp_path / "out"
    assert run(store.root, out, "--last-alert", str(last)) == 0
    assert (out / "comment.md").exists()


def test_pending_review_items_are_counted(tmp_path: Path) -> None:
    events = [held_event(3)]
    store = make_review_data(tmp_path / "data", events, [queue_item(events[0])])
    out = tmp_path / "out"
    assert run(store.root, out) == 0
    assert "1 item is waiting in the review PR" in (out / "body.md").read_text(encoding="utf-8")


def test_previous_status_shows_how_old_mains_data_was(tmp_path: Path) -> None:
    store = make_review_data(tmp_path / "data", [], [], sources=[campus_source()])
    previous = tmp_path / "previous.json"
    previous.write_text(
        json.dumps({"src_campus": {"last_attempt": "2026-10-17T11:00:00Z",
                                   "consecutive_failures": 0}}),
        encoding="utf-8",
    )  # fmt: skip
    out = tmp_path / "out"
    assert run(store.root, out, "--previous-status", str(previous)) == 0
    assert "48 hours" in (out / "body.md").read_text(encoding="utf-8")
    assert (out / "comment.md").exists()


def test_an_unreadable_previous_status_is_ignored(tmp_path: Path) -> None:
    store = make_review_data(tmp_path / "data", [], [])
    previous = tmp_path / "previous.json"
    previous.write_text("not json", encoding="utf-8")
    out = tmp_path / "out"
    assert run(store.root, out, "--previous-status", str(previous)) == 0
    assert "No earlier run is recorded." in (out / "body.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "content",
    ['["not", "an", "object"]', '{"created_at": "2026-10-19T01:00:00", "body": "x"}', "{oops"],
)
def test_a_malformed_last_alert_fails(tmp_path: Path, content: str) -> None:
    store = failing_store(tmp_path / "data")
    last = tmp_path / "last.json"
    last.write_text(content, encoding="utf-8")
    assert run(store.root, tmp_path / "out", "--last-alert", str(last)) == 1


def test_a_bad_owner_fails(tmp_path: Path) -> None:
    store = failing_store(tmp_path / "data")
    out = tmp_path / "out"
    code = main(["health-issue", "--data-dir", str(store.root), "--out", str(out),
                 "--owner", "not a login", "--now", NOW])  # fmt: skip
    assert code == 1


def test_switched_off_schedules_are_reported(tmp_path: Path) -> None:
    store = make_review_data(tmp_path / "data", [], [])
    states = tmp_path / "workflows.json"
    states.write_text(
        json.dumps(
            {"discover-events.yml": "disabled_inactivity", "discover-sources.yml": "active"}
        ),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    assert run(store.root, out, "--workflows", str(states)) == 0
    assert "discover-events.yml" in (out / "comment.md").read_text(encoding="utf-8")


def test_an_unreadable_workflows_file_means_unchecked(tmp_path: Path) -> None:
    store = make_review_data(tmp_path / "data", [], [])
    states = tmp_path / "workflows.json"
    states.write_text("not json", encoding="utf-8")
    out = tmp_path / "out"
    assert run(store.root, out, "--workflows", str(states)) == 0
    assert "couldn't be checked" in (out / "body.md").read_text(encoding="utf-8")


def test_the_settings_report_holds_names_and_booleans_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from netc.cli import EVENTS_SETTINGS, _write_settings

    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-value")
    monkeypatch.setenv("EVENTBRITE_TOKEN", "   ")
    path = tmp_path / "settings.json"
    _write_settings(path, EVENTS_SETTINGS)
    text = path.read_text(encoding="utf-8")
    assert json.loads(text) == {"OPENAI_API_KEY": True, "EVENTBRITE_TOKEN": False}
    assert "sk-secret-value" not in text


def test_a_missing_setting_reaches_the_health_issue(tmp_path: Path) -> None:
    store = make_review_data(tmp_path / "data", [], [])
    settings = tmp_path / "settings.json"
    settings.write_text('{"OPENAI_API_KEY": true, "EVENTBRITE_TOKEN": false}')
    out = tmp_path / "out"
    assert run(store.root, out, "--settings", str(settings)) == 0
    assert "Settings: **missing** `EVENTBRITE_TOKEN`." in (out / "body.md").read_text("utf-8")
    assert "setting:eventbrite_token" in (out / "comment.md").read_text("utf-8")


def test_a_failed_run_says_where_it_stopped(tmp_path: Path) -> None:
    store = make_review_data(tmp_path / "data", [], [])
    out = tmp_path / "out"
    assert run(store.root, out, "--failed-step", "Validate data") == 0
    body = (out / "body.md").read_text("utf-8")
    assert "This run stopped at **Validate data**, so none of its data reached main." in body
    assert "Nothing needs attention." not in body
    comment = (out / "comment.md").read_text("utf-8")
    assert comment.startswith("@timbertino1 the discovery bot needs your attention:")
    assert "<!-- netc-health-alert: run-failed -->" in comment


@pytest.mark.parametrize(
    "step", ["", "Validate data <img src=x>", "@timbertino1", "x" * 61, "Create the bot's token\n"]
)
def test_a_failed_step_must_be_plain_words(tmp_path: Path, step: str) -> None:
    store = make_review_data(tmp_path / "data", [], [])
    with pytest.raises(SystemExit):
        run(store.root, tmp_path / "out", "--failed-step", step)


@pytest.mark.parametrize(
    "step",
    ["Discover events", "Discover sources", "Validate data", "Create the bot's token",
     "Open or update the data PR"],
)  # fmt: skip
def test_every_step_the_workflows_name_is_accepted(tmp_path: Path, step: str) -> None:
    store = make_review_data(tmp_path / "data", [], [])
    assert run(store.root, tmp_path / "out", "--failed-step", step) == 0


def test_the_workflows_name_only_steps_that_exist() -> None:
    """FAILED_STEP's names must match the steps' own, or the issue names a step nobody can find;
    and both workflows must run the issue steps even when an earlier one failed."""
    import re

    import yaml

    for name in ("discover-events.yml", "discover-sources.yml"):
        workflow = yaml.safe_load((REPO / ".github" / "workflows" / name).read_text("utf-8"))
        steps = next(iter(workflow["jobs"].values()))["steps"]
        by_id = {s["id"]: s["name"] for s in steps if "id" in s}
        health = next(s for s in steps if s.get("name") == "Update the Discovery health issue")
        named = re.findall(r"steps\.(\w+)\.outcome == 'failure' && '((?:[^']|'')+)'",
                           health["env"]["FAILED_STEP"])  # fmt: skip
        assert {i for i, _ in named} == {"discover", "validate", "bot", "pr"}, name
        for step_id, label in named:
            assert by_id[step_id] == label.replace("''", "'"), (name, step_id)
        assert "!cancelled()" in health["if"]
        token = next(s for s in steps if s.get("id") == "issues")
        assert token["if"] == "${{ !cancelled() }}"
        restore = next(s for s in steps if s.get("name") == "Put main's data back")
        assert restore["if"] == "failure()"
        assert steps.index(restore) < steps.index(token)


REPO = Path(__file__).resolve().parents[3]
