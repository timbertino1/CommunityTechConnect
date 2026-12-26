"""Single requests to this project's own live services, for the daily security check.

The check needs to see what SafeHttp hides on purpose: a redirect's own status and Location,
and the status of a POST. So a probe sends exactly one request, never follows a redirect,
reads no body, and only talks to the hosts it was created with (the site, its www address
and the suggestion Worker). Every URL is still vetted like any other fetch: https on 443,
no user info or IP literals, and every resolved address public.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from types import TracebackType
from typing import Final, Literal, Self
from urllib.parse import urlsplit

import httpx

from netc.fetch.errors import FetchError, FetchTimeoutError, UnsafeURLError
from netc.fetch.robots import ROBOTS_USER_AGENT
from netc.fetch.safe_fetch import (
    CONNECT_TIMEOUT_SECONDS,
    Resolver,
    _VettedTransport,
    resolve_public,
    system_resolver,
)
from netc.fetch.urls import vet_url

TIMEOUT_SECONDS: Final = 20.0


@dataclass(frozen=True)
class ProbeResponse:
    status: int
    headers: Mapping[str, tuple[str, ...]]
    """Lower-case header name to every value sent for it, so a repeated header shows."""

    def values(self, name: str) -> tuple[str, ...]:
        return self.headers.get(name.lower(), ())


class LiveProbe:
    """One-request probes of a fixed set of hosts. Use as a context manager."""

    def __init__(
        self,
        hosts: Collection[str],
        *,
        site_domain: str,
        resolver: Resolver = system_resolver,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._hosts = frozenset(h.lower() for h in hosts)
        self._resolver = resolver
        self._client = httpx.Client(
            transport=transport or _VettedTransport(resolver),
            trust_env=False,
            follow_redirects=False,
            headers={"user-agent": f"{ROBOTS_USER_AGENT}/1.0 (+https://{site_domain}/about)"},
            timeout=httpx.Timeout(TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS),
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._client.close()

    def request(
        self,
        method: Literal["GET", "POST"],
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        json_body: object = None,
    ) -> ProbeResponse:
        """Send one request and return its status and headers; the body is never read.
        Raises a FetchError if the host isn't one of ours, isn't safe, or doesn't answer."""
        url = vet_url(url)
        host = (urlsplit(url).hostname or "").lower()
        if host not in self._hosts:
            raise UnsafeURLError(f"{host} is not one of the hosts this probe may check")
        resolve_public(host, self._resolver)
        try:
            request = self._client.build_request(
                method, url, headers=dict(headers or {}), json=json_body
            )
            response = self._client.send(request, stream=True)
            response.close()
        except httpx.TimeoutException as exc:
            raise FetchTimeoutError(f"{url} took too long to answer") from exc
        except httpx.HTTPError as exc:
            raise FetchError(f"{url} could not be reached: {type(exc).__name__}") from exc
        seen: dict[str, list[str]] = {}
        for name, value in response.headers.multi_items():
            seen.setdefault(name.lower(), []).append(value)
        return ProbeResponse(response.status_code, {k: tuple(v) for k, v in seen.items()})
