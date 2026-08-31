from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from hn_signal_scout.config import Settings
from hn_signal_scout.services.hn_client import HNClient, HNClientError


def make_client(
    transport: httpx.AsyncBaseTransport,
    *,
    retry_attempts: int = 3,
) -> tuple[HNClient, httpx.AsyncClient]:
    http = httpx.AsyncClient(
        base_url="https://hacker-news.firebaseio.com/v0/", transport=transport
    )
    client = HNClient(
        settings=Settings(hn_retry_attempts=retry_attempts),
        http_client=http,
        sleep=lambda _: _no_sleep(),
        random_value=lambda: 0.0,
        now=lambda: datetime(2026, 8, 29, 20, 0, tzinfo=UTC),
    )
    return client, http


async def _no_sleep() -> None:
    return None


@pytest.mark.asyncio
async def test_scan_deduplicates_feeds_and_filters_old_stories(
    hn_transport: httpx.MockTransport,
) -> None:
    client, http = make_client(hn_transport)
    try:
        result = await client.scan_hn(["top", "new"], max_stories=10)
    finally:
        await http.aclose()

    assert [story["id"] for story in result["stories"]] == [1, 2]
    assert result["stories"][0]["feeds"] == ["top", "new"]
    assert result["stories"][0]["title"] == "Agent & sandbox research"
    assert result["metadata"]["candidates_deduplicated"] == 3
    assert result["metadata"]["applied_max_stories"] == 10
    assert result["metadata"]["candidate_limit"] == 40
    assert result["untrusted_content"] is True


@pytest.mark.asyncio
async def test_search_finds_topic_stories_beyond_feed_slice() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "hn.algolia.com"
        assert request.url.path == "/api/v1/search_by_date"
        assert request.url.params["query"] == "hosted coding agents"
        assert request.url.params["tags"] == "story"
        assert request.url.params["hitsPerPage"] == "2"
        assert "points>=10" in request.url.params["numericFilters"]
        return httpx.Response(
            200,
            json={
                "hits": [
                    {
                        "objectID": "42",
                        "title": "Hosted &amp; inspectable agents",
                        "author": "alice",
                        "created_at_i": 1788019000,
                        "url": "https://example.test/agents",
                        "points": 88,
                        "num_comments": 17,
                    },
                    {
                        "objectID": "not-an-id",
                        "title": "Skipped malformed hit",
                    },
                ],
                "nbHits": 73,
                "nbPages": 37,
            },
        )

    client, http = make_client(httpx.MockTransport(handler))
    try:
        result = await client.search_hn(
            " hosted   coding agents ",
            max_results=2,
            max_age_days=60,
            min_points=10,
            sort_by="date",
        )
    finally:
        await http.aclose()

    assert result["source"] == "algolia_hn_search_api"
    assert result["discovery_only"] is True
    assert result["stories"] == [
        {
            "id": 42,
            "title": "Hosted & inspectable agents",
            "author": "alice",
            "created_at": "2026-08-29T15:56:40Z",
            "url": "https://example.test/agents",
            "hn_url": "https://news.ycombinator.com/item?id=42",
            "score": 88,
            "descendants": 17,
        }
    ]
    assert result["metadata"]["total_matches"] == 73


@pytest.mark.asyncio
async def test_search_applies_operator_default_and_hard_result_limits() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["hitsPerPage"] == "3"
        return httpx.Response(200, json={"hits": [], "nbHits": 0, "nbPages": 0})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = HNClient(
        settings=Settings(default_search_limit=3, hard_search_limit=3),
        http_client=http,
        now=lambda: datetime(2026, 8, 29, 20, 0, tzinfo=UTC),
    )
    try:
        result = await client.search_hn("agents", max_results=100)
    finally:
        await http.aclose()

    assert result["metadata"]["applied_max_results"] == 3


@pytest.mark.asyncio
async def test_story_bundle_is_breadth_first_sanitized_and_bounded(
    hn_transport: httpx.MockTransport,
) -> None:
    client, http = make_client(hn_transport)
    try:
        result = await client.get_story_bundle(1, comment_limit=3, max_depth=2)
    finally:
        await http.aclose()

    assert [comment["id"] for comment in result["comments"]] == [11, 12, 111]
    assert result["comments"][0]["text"] == (
        "Use reproducible sandboxes.\n\nPin dependencies & logs."
    )
    assert result["comments"][1]["deleted"] is True
    assert [node["id"] for node in result["comment_tree"]] == [11, 12]
    assert result["comment_tree"][0]["children"][0]["id"] == 111
    assert result["truncation"]["truncated"] is True
    assert "no public vote scores" in result["truncation"]["ordering_note"]


@pytest.mark.asyncio
async def test_missing_item_is_normal_first_use(
    hn_transport: httpx.MockTransport,
) -> None:
    client, http = make_client(hn_transport)
    try:
        result = await client.get_story_bundle(999)
    finally:
        await http.aclose()
    assert result["found"] is False


@pytest.mark.asyncio
async def test_updates_refetch_tracked_intersection(
    hn_transport: httpx.MockTransport,
) -> None:
    client, http = make_client(hn_transport)
    try:
        result = await client.get_updates([11, 111])
    finally:
        await http.aclose()
    assert result["tracked_intersection_ids"] == [11]
    assert result["refetched_tracked_items"][0]["id"] == 11
    assert result["metadata"]["updates_are_hints_only"] is True


@pytest.mark.asyncio
async def test_transient_failure_retries_and_permanent_4xx_does_not() -> None:
    calls: dict[str, int] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls[path] = calls.get(path, 0) + 1
        if path.endswith("updates.json") and calls[path] < 3:
            return httpx.Response(503, json={"error": "retry"})
        if path.endswith("updates.json"):
            return httpx.Response(200, json={"items": [], "profiles": []})
        return httpx.Response(404, json={"error": "missing"})

    client, http = make_client(httpx.MockTransport(handler))
    try:
        await client.get_updates()
        with pytest.raises(HNClientError, match="HTTP 404"):
            await client.get_story_bundle(42)
    finally:
        await http.aclose()
    assert calls["/v0/updates.json"] == 3
    assert calls["/v0/item/42.json"] == 1


@pytest.mark.asyncio
async def test_item_cache_avoids_duplicate_request(
    hn_payloads: dict[str, Any],
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=hn_payloads["item/1.json"])

    client, http = make_client(httpx.MockTransport(handler))
    cache: dict[int, dict[str, Any] | None] = {}
    try:
        first = await client._get_item(1, cache)
        second = await client._get_item(1, cache)
    finally:
        await http.aclose()
    assert first == second
    assert calls == 1


class SlowTransport(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        del request
        await asyncio.sleep(0.05)
        return httpx.Response(200, json=[])


class PartiallySlowScanTransport(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("topstories.json"):
            return httpx.Response(200, json=list(range(1, 11)))
        item_id = int(request.url.path.removesuffix(".json").rsplit("/", 1)[1])
        await asyncio.sleep(0.03)
        return httpx.Response(
            200,
            json={
                "by": "alice",
                "descendants": 0,
                "id": item_id,
                "score": 10,
                "time": 1788020000,
                "title": f"Story {item_id}",
                "type": "story",
            },
        )


@pytest.mark.asyncio
async def test_total_invocation_timeout_is_enforced() -> None:
    http = httpx.AsyncClient(
        base_url="https://hacker-news.firebaseio.com/v0/", transport=SlowTransport()
    )
    client = HNClient(
        settings=Settings(hn_total_timeout_seconds=0.001), http_client=http
    )
    try:
        with pytest.raises(HNClientError, match="total timeout"):
            await client.scan_hn(["top"])
    finally:
        await http.aclose()


@pytest.mark.asyncio
async def test_scan_returns_completed_batches_when_candidate_fetch_times_out() -> None:
    http = httpx.AsyncClient(
        base_url="https://hacker-news.firebaseio.com/v0/",
        transport=PartiallySlowScanTransport(),
    )
    client = HNClient(
        settings=Settings(
            hn_total_timeout_seconds=0.1,
            hn_concurrency=1,
            default_story_limit=10,
            hard_story_limit=10,
            scan_candidate_multiplier=1,
            hard_scan_candidate_limit=10,
        ),
        http_client=http,
        now=lambda: datetime(2026, 8, 29, 20, 0, tzinfo=UTC),
    )
    try:
        result = await client.scan_hn(["top"])
    finally:
        await http.aclose()

    assert 0 < len(result["stories"]) < 10
    assert result["partial"] is True
    assert result["metadata"]["candidate_fetch_timed_out"] is True
    assert result["metadata"]["candidate_items_fetched"] == len(result["stories"])


def test_discovery_limits_load_from_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HN_SCOUT_DEFAULT_STORY_LIMIT", "90")
    monkeypatch.setenv("HN_SCOUT_HARD_STORY_LIMIT", "240")
    monkeypatch.setenv("HN_SCOUT_SCAN_CANDIDATE_MULTIPLIER", "5")
    monkeypatch.setenv("HN_SCOUT_HARD_SCAN_CANDIDATE_LIMIT", "600")
    monkeypatch.setenv("HN_SCOUT_DEFAULT_SEARCH_LIMIT", "60")
    monkeypatch.setenv("HN_SCOUT_HARD_SEARCH_LIMIT", "120")

    configured = Settings.from_env()

    assert configured.default_story_limit == 90
    assert configured.hard_story_limit == 240
    assert configured.scan_candidate_multiplier == 5
    assert configured.hard_scan_candidate_limit == 600
    assert configured.default_search_limit == 60
    assert configured.hard_search_limit == 120


def test_discovery_defaults_cannot_exceed_hard_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HN_SCOUT_DEFAULT_STORY_LIMIT", "201")
    monkeypatch.setenv("HN_SCOUT_HARD_STORY_LIMIT", "200")

    with pytest.raises(RuntimeError, match="DEFAULT_STORY_LIMIT"):
        Settings.from_env()
