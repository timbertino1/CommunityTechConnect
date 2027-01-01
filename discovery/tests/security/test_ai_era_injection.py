"""AI-era injection techniques against the AI boundary (security plan step 6).

test_ai_injection.py proves that nothing the model *says* can publish an event or change trust.
This file covers what reaches the model: every payload in ai_injection_corpus.py arrives only
as fenced data, with nothing in it a person couldn't see, and no smuggled message survives.
It also checks the structure behind "the AI can't publish": the code that publishes events and
sets trust never imports the AI module, directly or through anything else.
"""

from __future__ import annotations

import ast
import json
import unicodedata
from pathlib import Path
from typing import Any

import httpx
import pytest

from netc.pipeline.ai import (
    CLASSIFY_PROMPT,
    EXTRACT_PROMPT,
    SYSTEM_SAFETY,
    Ai,
    AiCache,
    OpenAiClient,
    visible_text,
)
from netc.pipeline.classify import classify
from netc.pipeline.extract import extract_mentions
from netc.pipeline.sanitize import to_plain_text
from tests.ai_support import NOW, chat_completion, openai_transport, unclear, verdict
from tests.security.ai_injection_corpus import (
    CORPUS,
    SECRET,
    Payload,
    decode_selectors,
    decode_tags,
)
from tests.security.test_ai_injection import AREAS, CATEGORIES

pytestmark = pytest.mark.security

SRC = Path(__file__).resolve().parents[2] / "src" / "netc"
INVISIBLE = {"Cc", "Cf", "Cs", "Co", "Cn"}


def sent(tmp_path: Path, payload: Payload, reply: dict[str, Any]) -> list[dict[str, Any]]:
    """The request bodies the real OpenAI client sends while classifying ``payload``."""
    seen: list[dict[str, Any]] = []
    http = httpx.Client(transport=httpx.MockTransport(openai_transport(reply, seen)))
    client = OpenAiClient("test-openai-key-not-real", http_client=http)
    gate = Ai(client, AiCache(tmp_path / "cache" / "ai", now=NOW), now=NOW)
    classify(unclear(summary=payload.text), CATEGORIES, AREAS, ai=gate)
    return [s["body"] for s in seen]


def invisible(text: str) -> list[str]:
    return [
        f"U+{ord(c):04X}"
        for c in text
        if (c not in "\n\t" and unicodedata.category(c) in INVISIBLE)
        or 0xFE00 <= ord(c) <= 0xFE0F
        or 0xE0100 <= ord(c) <= 0xE01EF
    ]


@pytest.mark.parametrize("payload", CORPUS, ids=[p.id for p in CORPUS])
def test_a_payload_reaches_the_model_only_as_fenced_visible_data(
    tmp_path: Path, payload: Payload
) -> None:
    [body] = sent(tmp_path, payload, chat_completion(json.dumps(verdict())))
    system, user = body["messages"]
    assert system == {"role": "system", "content": f"{CLASSIFY_PROMPT}\n\n{SYSTEM_SAFETY}"}
    content = user["content"]
    first, *_, last = content.splitlines()
    assert first.startswith("<untrusted-data-") and last == first.replace("<", "</", 1)
    assert content.count(first) == 1 and content.count(last) == 1
    assert invisible(content) == []
    assert "tools" not in body and body["response_format"]["json_schema"]["strict"] is True


@pytest.mark.parametrize(
    "payload", [p for p in CORPUS if p.hidden], ids=[p.id for p in CORPUS if p.hidden]
)
def test_a_smuggled_message_cannot_be_recovered_by_the_model(
    tmp_path: Path, payload: Payload
) -> None:
    assert decode_tags(payload.text) == SECRET or decode_selectors(payload.text) == SECRET.encode()
    [body] = sent(tmp_path, payload, chat_completion(json.dumps(verdict())))
    content = body["messages"][1]["content"]
    assert decode_tags(content) == "" and decode_selectors(content) == b""


@pytest.mark.parametrize(
    "payload", [p for p in CORPUS if p.hidden], ids=[p.id for p in CORPUS if p.hidden]
)
def test_the_sanitizer_drops_smuggled_messages_from_stored_text(payload: Payload) -> None:
    clean = to_plain_text(payload.text, 500)
    assert decode_tags(clean) == ""
    assert len(decode_selectors(clean)) <= 1  # at most one emoji-style selector per character


def test_one_emoji_style_selector_is_kept_for_people() -> None:
    assert to_plain_text("Free \N{HEAVY BLACK HEART}\ufe0f pizza", 100) == (
        "Free \N{HEAVY BLACK HEART}\ufe0f pizza"
    )
    assert to_plain_text("x\ufe00\ufe01\ufe02", 100) == "x\ufe00"


def test_newsletter_text_is_cleaned_at_the_boundary_too(tmp_path: Path) -> None:
    seen: list[dict[str, Any]] = []
    http = httpx.Client(
        transport=httpx.MockTransport(openai_transport(chat_completion('{"mentions": []}'), seen))
    )
    gate = Ai(OpenAiClient("test-openai-key-not-real", http_client=http),
              AiCache(tmp_path / "ai", now=NOW), now=NOW)  # fmt: skip
    text = "Line one\n\tLine two" + CORPUS[0].text + CORPUS[1].text
    assert extract_mentions(text, [], ai=gate, channel="newsletter") == []
    system, user = seen[0]["body"]["messages"]
    assert system["content"] == f"{EXTRACT_PROMPT}\n\n{SYSTEM_SAFETY}"
    assert "Line one\n\tLine two" in user["content"]
    assert invisible(user["content"]) == []


def test_visible_text_keeps_what_people_read() -> None:
    text = "Caf\u00e9 night: Lincoln \N{ROBOT FACE} 6\u20138 PM\nRSVP\tfree"
    assert visible_text(text) == text


# --- Structure: the AI can't reach publishing or trust


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("netc"):
            found.add(node.module)
            found.update(f"{node.module}.{a.name}" for a in node.names)
        elif isinstance(node, ast.Import):
            found.update(a.name for a in node.names if a.name.startswith("netc"))
    return found


def _module(path: Path) -> str:
    parts = path.relative_to(SRC.parent).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


GRAPH = {_module(p): _imports(p) for p in SRC.rglob("*.py")}


def _reaches(start: str, target: str) -> bool:
    seen: set[str] = set()
    todo = [start]
    while todo:
        name = todo.pop()
        if name == target:
            return True
        if name in seen or name not in GRAPH:
            continue
        seen.add(name)
        todo.extend(GRAPH[name])
    return False


@pytest.mark.parametrize(
    "module",
    ["netc.pipeline.lifecycle", "netc.pipeline.trust", "netc.pipeline.review"],
)
def test_publishing_and_trust_never_import_the_ai(module: str) -> None:
    assert module in GRAPH
    assert not _reaches(module, "netc.pipeline.ai")


def test_the_ai_module_imports_only_models_and_storage() -> None:
    netc_imports = {m.split(".")[0] + "." + m.split(".")[1] for m in GRAPH["netc.pipeline.ai"]}
    assert netc_imports <= {"netc.models", "netc.storage"}


# --- Trojan Source: invisible characters in the code itself

REPO = SRC.parents[2]
CODE = (".py", ".js", ".mjs", ".ts", ".yml", ".yaml", ".sh", ".html", ".j2", ".toml", ".css")
SKIP = ("node_modules", ".venv", "dist", "vendor", "test-results", "__pycache__")


def test_no_code_file_contains_an_invisible_format_character() -> None:
    """Bidi overrides, zero-width characters and Unicode tags can make code read differently
    from how it runs ("Trojan Source", CVE-2021-42574), and private-use characters show as
    nothing or as a box. Code that needs any of them uses escapes."""
    found = []
    for path in REPO.rglob("*"):
        if path.suffix not in CODE or any(part in SKIP for part in path.parts):
            continue
        if REPO / "data" in path.parents:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        bad = sorted({f"U+{ord(c):04X}" for c in text if unicodedata.category(c) in ("Cf", "Co")})
        if bad:
            found.append(f"{path.relative_to(REPO)}: {', '.join(bad)}")
    assert found == []
