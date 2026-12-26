"""LiveProbe: one request, our own hosts only, no redirects followed (security plan step 1)."""

from __future__ import annotations

import json

import httpx
import pytest

from netc.fetch import FetchError, FetchTimeoutError, UnsafeURLError
from netc.fetch.probe import LiveProbe
from tests.fetch_support import FakeResolver

pytestmark = pytest.mark.security

HOSTS = ["site.example", "www.site.example", "worker.example"]


def recording(seen: list[httpx.Request]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    return httpx.MockTransport(handler)


def probe(handler: httpx.MockTransport, resolver: FakeResolver | None = None) -> LiveProbe:
    return LiveProbe(
        HOSTS, site_domain="site.example", resolver=resolver or FakeResolver(), transport=handler
    )


def test_it_refuses_a_host_it_was_not_given() -> None:
    seen: list[httpx.Request] = []
    transport = recording(seen)
    with probe(transport) as p, pytest.raises(UnsafeURLError):
        p.request("GET", "https://elsewhere.example/")
    assert seen == []


def test_it_refuses_a_host_that_resolves_to_a_private_address() -> None:
    seen: list[httpx.Request] = []
    transport = recording(seen)
    resolver = FakeResolver({"site.example": ["10.0.0.5"]})
    with probe(transport, resolver) as p, pytest.raises(UnsafeURLError):
        p.request("GET", "https://site.example/")
    assert seen == []


def test_it_refuses_another_port() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200))
    with probe(transport) as p, pytest.raises(UnsafeURLError):
        p.request("GET", "https://site.example:8443/")


def test_a_redirect_is_reported_not_followed() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(301, headers={"location": "https://site.example/"})

    with probe(httpx.MockTransport(handler)) as p:
        response = p.request("GET", "https://www.site.example/")
    assert response.status == 301
    assert response.values("Location") == ("https://site.example/",)
    assert seen == ["https://www.site.example/"]


def test_a_repeated_header_keeps_every_value() -> None:
    headers = [("content-security-policy", "a"), ("Content-Security-Policy", "b")]
    with probe(httpx.MockTransport(lambda r: httpx.Response(200, headers=headers))) as p:
        response = p.request("GET", "https://site.example/")
    assert response.values("content-security-policy") == ("a", "b")


def test_a_post_sends_the_origin_and_json_body() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(403)

    with probe(httpx.MockTransport(handler)) as p:
        response = p.request(
            "POST",
            "https://worker.example/suggest",
            headers={"origin": "https://example.invalid"},
            json_body={"url": "https://example.org/"},
        )
    assert response.status == 403
    [request] = seen
    assert request.headers["origin"] == "https://example.invalid"
    assert json.loads(request.content) == {"url": "https://example.org/"}
    assert request.headers["user-agent"].startswith("NETechConnectBot/")


def test_network_errors_become_fetch_errors() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with probe(httpx.MockTransport(broken)) as p, pytest.raises(FetchError):
        p.request("GET", "https://site.example/")
    with probe(httpx.MockTransport(slow)) as p, pytest.raises(FetchTimeoutError):
        p.request("GET", "https://site.example/")
