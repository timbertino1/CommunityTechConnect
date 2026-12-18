"""De-duplication (T059; FR-006, research R11).

Two events are the same when they share a canonical original URL (their id), or when their
titles are at least 85 similar (rapidfuzz token-set ratio), their locations are compatible (same
city, or both online), and either they start within 30 minutes of each other on the same Central
Time day, or one of them lasts several days and their days overlap (a conference listed as
Mar 2-5 with its training days in one place and as Mar 4-5 in another). Merged events keep
every listing and the oldest event's id; the link shown is the organizer's own page over an
event platform, and a platform over an aggregator.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import Final
from urllib.parse import urlsplit

from rapidfuzz import fuzz

from netc.models import Event, SourceListing
from netc.pipeline.timeutil import CENTRAL

MAX_START_GAP: Final = timedelta(minutes=30)
MIN_TITLE_SIMILARITY: Final = 85.0

# Hosts where organizers publish events on a shared platform (still the organizer's page).
PLATFORM_HOSTS: Final = frozenset(
    {"meetup.com", "luma.com", "lu.ma", "eventbrite.com", "usnua.com", "groups.drupal.org"}
)
# Sites that list other people's events.
AGGREGATOR_HOSTS: Final = frozenset(
    {"dev.events", "allevents.in", "10times.com", "eventful.com", "happeningnext.com", "patch.com"}
)


def same_event(a: Event, b: Event) -> bool:
    if a.id == b.id:
        return True
    if fuzz.token_set_ratio(a.title.casefold(), b.title.casefold()) < MIN_TITLE_SIMILARITY:
        return False
    if not _compatible_location(a, b):
        return False
    same_day = a.start.astimezone(CENTRAL).date() == b.start.astimezone(CENTRAL).date()
    if same_day and abs(a.start - b.start) <= MAX_START_GAP:
        return True
    return _overlapping_multi_day(a, b)


def _overlapping_multi_day(a: Event, b: Event) -> bool:
    """One event spans more than one Central Time day and the two share at least one day."""
    a_first, a_last = _central_days(a)
    b_first, b_last = _central_days(b)
    if a_first == a_last and b_first == b_last:
        return False
    return a_first <= b_last and b_first <= a_last


def _central_days(event: Event) -> tuple[date, date]:
    """The first and last Central Time day the event covers (an end at midnight belongs to the
    day before)."""
    first = event.start.astimezone(CENTRAL).date()
    last = (event.ends_at - timedelta(seconds=1)).astimezone(CENTRAL).date()
    return first, max(first, last)


def deduplicate(events: Iterable[Event]) -> list[Event]:
    """Merge every group of matching events (matches chain), keeping first-seen order."""
    items = list(events)
    parent = list(range(len(items)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if root(i) != root(j) and same_event(items[i], items[j]):
                parent[root(j)] = root(i)

    groups: dict[int, list[Event]] = {}
    for i, event in enumerate(items):
        groups.setdefault(root(i), []).append(event)
    return [merge_all(group) for group in groups.values()]


def merge_all(group: list[Event]) -> Event:
    oldest = min(group, key=lambda e: (e.first_seen, e.id))
    merged = oldest
    for event in group:
        if event is not oldest:
            merged = merge(merged, event)
    return merged


def merge(primary: Event, other: Event) -> Event:
    """Combine ``other`` into ``primary``; ``primary`` keeps its id, slug, and review state."""
    listings = _merge_listings(primary.listings, other.listings)
    best = min((primary, other), key=lambda e: _link_rank(e.original_url))
    categories = list(dict.fromkeys([*primary.categories, *other.categories]))[:3]
    return primary.model_copy(
        update={
            "original_url": best.original_url,
            "listings": listings,
            "categories": categories,
            "first_seen": min(primary.first_seen, other.first_seen),
            "last_verified": max(primary.last_verified, other.last_verified),
            **_merged_times(primary, other),
        }
    )


def _merged_times(primary: Event, other: Event) -> dict[str, datetime | None]:
    """The earliest publish time and the latest change (feature 002). A public event stored
    before ``published_at`` existed counts as published when first seen; a change older than
    the merged publish time is one no follower saw, so it is dropped. Two events that both
    lack ``published_at`` keep it null (the feed then falls back to ``first_seen``)."""

    def published(e: Event) -> datetime | None:
        if e.published_at is not None:
            return e.published_at
        return e.first_seen if e.review_state == "published" else None

    times = [t for t in (published(primary), published(other)) if t is not None]
    changes = [t for t in (primary.changed_at, other.changed_at) if t is not None]
    published_at = min(times) if times else None
    if primary.published_at is None and other.published_at is None:
        published_at = None
    changed_at = max(changes) if changes else None
    if published_at is not None and changed_at is not None and changed_at < published_at:
        changed_at = None
    return {"published_at": published_at, "changed_at": changed_at}


def link_rank(url: str) -> int:
    """0 = the organizer's own site, 1 = an event platform, 2 = an aggregator."""
    return _link_rank(url)


def _link_rank(url: str) -> int:
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    if host in AGGREGATOR_HOSTS:
        return 2
    if host in PLATFORM_HOSTS or host.endswith(".eventbrite.com"):
        return 1
    return 0


def _merge_listings(first: list[SourceListing], second: list[SourceListing]) -> list[SourceListing]:
    """All listings, one per (source, url); a newer copy of a listing replaces the older."""
    merged: dict[tuple[str, str], SourceListing] = {}
    for listing in [*first, *second]:
        key = (listing.source_id, listing.url)
        current = merged.get(key)
        if current is None or listing.last_seen >= current.last_seen:
            merged[key] = listing
    return list(merged.values())


def _compatible_location(a: Event, b: Event) -> bool:
    if a.location.online and b.location.online:
        return True
    if a.location.online != b.location.online:
        return False
    if a.location.city and b.location.city:
        return a.location.city.casefold() == b.location.city.casefold()
    return a.area == b.area
