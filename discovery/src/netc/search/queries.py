"""The weekly web-search sweep: {topic} x {place} queries (T085; research R6).

The full set is larger than one week's share, so each week runs the WEEKLY_QUERIES that ran
least recently (never-run first, then oldest), and every query comes round about every two
weeks. That's about 220 searches a month.

Security and network groups get extra queries: several security topics, and the security
chapters and conferences Nebraska has or might have, by name. "Network engineering" stands in
for "networking", which mostly finds business networking mixers.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Final

WEEKLY_QUERIES: Final = 50

PLACES: Final = ("Omaha", "Lincoln", "Nebraska")
TOPICS: Final = (
    "tech", "AI", "cybersecurity", "information security", "network security",
    "ethical hacking", "programming", "cloud", "data", "network engineering", "DevOps",
    "web development", "IT",
)  # fmt: skip
GROUP_WORDS: Final = ("meetup", "user group")
EVENT_WORDS: Final = ("conference", "workshop", "hackathon")
SECURITY_GROUPS: Final = (
    "ISSA chapter", "OWASP chapter", "ISC2 chapter", "ISACA chapter", "InfraGard", "BSides",
    "WiCyS",
)  # fmt: skip
"""Security groups that meet as local chapters or conferences, searched by name in each place."""


def all_queries() -> list[str]:
    groups = [
        f"{place} {topic} {word}" for place in PLACES for topic in TOPICS for word in GROUP_WORDS
    ]
    events = [f"{place} tech {word}" for place in PLACES for word in EVENT_WORDS]
    security = [f"{place} {group}" for place in PLACES for group in SECURITY_GROUPS]
    return groups + events + security


def weekly_queries(last_run: Mapping[str, date], *, n: int = WEEKLY_QUERIES) -> list[str]:
    """This week's queries: least recently run first, ties in a fixed order."""
    queries = all_queries()
    ranked = sorted(range(len(queries)), key=lambda i: (last_run.get(queries[i], date.min), i))
    return [queries[i] for i in ranked[:n]]
