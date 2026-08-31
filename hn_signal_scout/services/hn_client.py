"""Bounded asynchronous client for the official Firebase Hacker News API."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import httpx

from hn_signal_scout.config import Settings
from hn_signal_scout.config import settings as default_settings
from hn_signal_scout.util.html_text import html_to_plain_text

logger = logging.getLogger(__name__)

VALID_FEEDS = ("top", "new", "best", "ask", "show")


class HNClientError(RuntimeError):
    """A bounded, user-presentable HN API failure."""


def _utc_iso(timestamp: int | float | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, tz=UTC).isoformat().replace("+00:00", "Z")


class HNClient:
    """Fetch and normalize HN data without exposing raw N+1 calls to the model."""

    def __init__(
        self,
        *,
        settings: Settings = default_settings,
        http_client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        random_value: Callable[[], float] = random.random,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.settings = settings
        self._owns_http_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            base_url=f"{settings.hn_base_url}/",
            timeout=httpx.Timeout(settings.hn_request_timeout_seconds),
            headers={"User-Agent": "hn-signal-scout/0.1"},
        )
        self._semaphore = asyncio.Semaphore(settings.hn_concurrency)
        self._sleep = sleep
        self._random_value = random_value
        self._now = now

    async def __aenter__(self) -> HNClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_http_client:
            await self._http.aclose()

    async def _get_json(
        self, path: str, *, params: Mapping[str, str | int] | None = None
    ) -> Any:
        started = time.monotonic()
        last_error: Exception | None = None
        for attempt in range(self.settings.hn_retry_attempts):
            try:
                async with self._semaphore:
                    response = await self._http.get(path, params=params)
                if 400 <= response.status_code < 500:
                    response.raise_for_status()
                if response.status_code >= 500:
                    response.raise_for_status()
                payload = response.json()
                logger.info(
                    "hn_request",
                    extra={
                        "path": path,
                        "status": response.status_code,
                        "attempt": attempt + 1,
                        "latency_ms": round((time.monotonic() - started) * 1000),
                    },
                )
                return payload
            except httpx.HTTPStatusError as exc:
                last_error = exc
                if 400 <= exc.response.status_code < 500:
                    raise HNClientError(
                        f"HN API rejected {path} with HTTP {exc.response.status_code}"
                    ) from exc
            except (httpx.TimeoutException, httpx.TransportError, ValueError) as exc:
                last_error = exc

            if attempt + 1 < self.settings.hn_retry_attempts:
                delay = (0.2 * (2**attempt)) + (0.1 * self._random_value())
                logger.warning(
                    "hn_request_retry",
                    extra={"path": path, "attempt": attempt + 1, "delay": delay},
                )
                await self._sleep(delay)

        logger.error(
            "hn_request_failed",
            extra={
                "path": path,
                "attempts": self.settings.hn_retry_attempts,
                "latency_ms": round((time.monotonic() - started) * 1000),
            },
        )
        raise HNClientError(
            f"HN API request failed for {path}: {last_error}"
        ) from last_error

    async def _get_item(
        self, item_id: int, cache: dict[int, dict[str, Any] | None]
    ) -> dict[str, Any] | None:
        if item_id in cache:
            logger.debug("hn_item_cache_hit", extra={"item_id": item_id})
            return cache[item_id]
        payload = await self._get_json(f"item/{item_id}.json")
        item = payload if isinstance(payload, dict) else None
        cache[item_id] = item
        return item

    async def _get_items(
        self, item_ids: Sequence[int], cache: dict[int, dict[str, Any] | None]
    ) -> list[dict[str, Any] | None]:
        return list(
            await asyncio.gather(
                *(self._get_item(item_id, cache) for item_id in item_ids)
            )
        )

    def _normalize_story(
        self,
        item: dict[str, Any],
        *,
        feeds: Sequence[str] = (),
        include_child_ids: bool = False,
    ) -> dict[str, Any]:
        item_id = int(item["id"])
        child_ids = [
            int(value) for value in item.get("kids", []) if isinstance(value, int)
        ]
        normalized = {
            "id": item_id,
            "type": item.get("type"),
            "title": html_to_plain_text(item.get("title"), limit=500),
            "author": item.get("by"),
            "created_at": _utc_iso(item.get("time")),
            "url": item.get("url"),
            "hn_url": f"https://news.ycombinator.com/item?id={item_id}",
            "score": item.get("score"),
            "descendants": item.get("descendants", 0),
            "deleted": bool(item.get("deleted", False)),
            "dead": bool(item.get("dead", False)),
            "feeds": list(feeds),
            "top_level_comment_count": len(child_ids),
        }
        if include_child_ids:
            normalized["child_ids"] = child_ids[: self.settings.hard_comment_limit]
            normalized["child_ids_truncated"] = (
                len(child_ids) > self.settings.hard_comment_limit
            )
        return normalized

    def _normalize_comment(self, item: dict[str, Any], *, depth: int) -> dict[str, Any]:
        item_id = int(item["id"])
        raw_child_ids = [
            int(value) for value in item.get("kids", []) if isinstance(value, int)
        ]
        child_ids = raw_child_ids[: self.settings.hard_comment_limit]
        return {
            "id": item_id,
            "parent_id": item.get("parent"),
            "author": item.get("by"),
            "created_at": _utc_iso(item.get("time")),
            "text": html_to_plain_text(
                item.get("text"), limit=self.settings.comment_text_limit
            ),
            "deleted": bool(item.get("deleted", False)),
            "dead": bool(item.get("dead", False)),
            "depth": depth,
            "child_ids": child_ids,
            "child_ids_total": len(raw_child_ids),
            "child_ids_truncated": len(raw_child_ids) > len(child_ids),
            "hn_url": f"https://news.ycombinator.com/item?id={item_id}",
            "children": [],
        }

    async def scan_hn(
        self,
        feeds: list[str],
        *,
        max_stories: int | None = None,
        max_age_hours: int = 24,
        min_story_score: int | None = None,
    ) -> dict[str, Any]:
        """Return compact normalized stories from multiple official feeds."""
        return await self._scan_hn(
            feeds,
            max_stories=max_stories,
            max_age_hours=max_age_hours,
            min_story_score=min_story_score,
        )

    async def _scan_hn(
        self,
        feeds: list[str],
        *,
        max_stories: int | None,
        max_age_hours: int,
        min_story_score: int | None,
    ) -> dict[str, Any]:
        deadline = (
            asyncio.get_running_loop().time() + self.settings.hn_total_timeout_seconds
        )
        invalid = sorted(set(feeds).difference(VALID_FEEDS))
        if invalid:
            raise ValueError(f"invalid HN feeds: {', '.join(invalid)}")
        selected_feeds = list(dict.fromkeys(feeds))
        if not selected_feeds:
            raise ValueError("at least one feed is required")
        requested_story_limit = (
            max_stories
            if max_stories is not None
            else self.settings.default_story_limit
        )
        story_limit = min(max(1, requested_story_limit), self.settings.hard_story_limit)
        age_hours = min(max(1, max_age_hours), 24 * 30)
        if min_story_score is not None:
            min_story_score = max(0, min_story_score)

        try:
            raw_feeds = await asyncio.wait_for(
                asyncio.gather(
                    *(self._get_json(f"{feed}stories.json") for feed in selected_feeds)
                ),
                timeout=max(0, deadline - asyncio.get_running_loop().time()),
            )
        except TimeoutError as exc:
            raise HNClientError("HN scan exceeded its total timeout") from exc
        feed_ids: dict[str, list[int]] = {}
        memberships: dict[int, list[str]] = {}
        for feed, payload in zip(selected_feeds, raw_feeds, strict=True):
            ids = [int(value) for value in payload if isinstance(value, int)]
            feed_ids[feed] = ids
            for item_id in ids:
                memberships.setdefault(item_id, []).append(feed)

        candidate_limit = min(
            self.settings.hard_scan_candidate_limit,
            story_limit * self.settings.scan_candidate_multiplier,
        )
        candidates: list[int] = []
        seen: set[int] = set()
        offset = 0
        while len(candidates) < candidate_limit:
            added = False
            for feed in selected_feeds:
                ids = feed_ids[feed]
                if offset >= len(ids):
                    continue
                added = True
                item_id = ids[offset]
                if item_id not in seen:
                    seen.add(item_id)
                    candidates.append(item_id)
                    if len(candidates) >= candidate_limit:
                        break
            if not added:
                break
            offset += 1

        cache: dict[int, dict[str, Any] | None] = {}
        candidate_fetch_timed_out = False
        batch_size = max(1, self.settings.hn_concurrency * 2)
        for offset in range(0, len(candidates), batch_size):
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                candidate_fetch_timed_out = True
                break
            batch = candidates[offset : offset + batch_size]
            try:
                await asyncio.wait_for(self._get_items(batch, cache), timeout=remaining)
            except TimeoutError:
                candidate_fetch_timed_out = True
                break
        items = [cache[item_id] for item_id in candidates if item_id in cache]
        cutoff = self._now() - timedelta(hours=age_hours)
        stories: list[dict[str, Any]] = []
        for item in items:
            if not item or item.get("type") not in {"story", "job"}:
                continue
            created_at = item.get("time")
            if (
                created_at is None
                or datetime.fromtimestamp(created_at, tz=UTC) < cutoff
            ):
                continue
            if (
                min_story_score is not None
                and int(item.get("score", 0)) < min_story_score
            ):
                continue
            stories.append(
                self._normalize_story(item, feeds=memberships.get(int(item["id"]), []))
            )
            if len(stories) >= story_limit:
                break

        fetched_at = self._now().isoformat().replace("+00:00", "Z")
        result = {
            "source": "official_hacker_news_firebase_api",
            "untrusted_content": True,
            "partial": candidate_fetch_timed_out,
            "fetched_at": fetched_at,
            "feeds": selected_feeds,
            "stories": stories,
            "metadata": {
                "requested_max_stories": max_stories,
                "default_max_stories": self.settings.default_story_limit,
                "applied_max_stories": story_limit,
                "candidate_limit": candidate_limit,
                "candidates_deduplicated": len(candidates),
                "candidate_items_fetched": len(cache),
                "candidate_fetch_timed_out": candidate_fetch_timed_out,
                "stories_returned": len(stories),
                "max_age_hours": age_hours,
                "comment_ordering": "not_applicable_no_comments_returned",
            },
        }
        logger.info(
            "hn_scan_completed",
            extra={
                "feeds": selected_feeds,
                "candidates_deduplicated": len(candidates),
                "candidate_items_fetched": len(cache),
                "candidate_fetch_timed_out": candidate_fetch_timed_out,
                "stories_returned": len(stories),
                "model_result_bytes": len(json.dumps(result).encode()),
            },
        )
        return result

    async def search_hn(
        self,
        query: str,
        *,
        max_results: int | None = None,
        max_age_days: int = 30,
        min_points: int | None = None,
        sort_by: Literal["relevance", "date"] = "relevance",
    ) -> dict[str, Any]:
        """Search the HN Algolia index for bounded story discovery."""
        try:
            return await asyncio.wait_for(
                self._search_hn(
                    query,
                    max_results=max_results,
                    max_age_days=max_age_days,
                    min_points=min_points,
                    sort_by=sort_by,
                ),
                timeout=self.settings.hn_total_timeout_seconds,
            )
        except TimeoutError as exc:
            raise HNClientError("HN search exceeded its total timeout") from exc

    async def _search_hn(
        self,
        query: str,
        *,
        max_results: int | None,
        max_age_days: int,
        min_points: int | None,
        sort_by: Literal["relevance", "date"],
    ) -> dict[str, Any]:
        clean_query = " ".join(query.split())
        if not clean_query:
            raise ValueError("search query must not be empty")
        if len(clean_query) > 200:
            raise ValueError("search query must be at most 200 characters")
        if sort_by not in {"relevance", "date"}:
            raise ValueError("sort_by must be relevance or date")

        requested_result_limit = (
            max_results
            if max_results is not None
            else self.settings.default_search_limit
        )
        result_limit = min(
            max(1, requested_result_limit), self.settings.hard_search_limit
        )
        age_days = min(max(1, max_age_days), self.settings.hard_search_age_days)
        minimum_points = max(0, min_points) if min_points is not None else None
        cutoff = int((self._now() - timedelta(days=age_days)).timestamp())
        numeric_filters = [f"created_at_i>{cutoff}"]
        if minimum_points is not None:
            numeric_filters.append(f"points>={minimum_points}")

        endpoint = "search_by_date" if sort_by == "date" else "search"
        payload = await self._get_json(
            f"{self.settings.hn_search_base_url}/{endpoint}",
            params={
                "query": clean_query,
                "tags": "story",
                "numericFilters": ",".join(numeric_filters),
                "hitsPerPage": result_limit,
                "page": 0,
            },
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("hits"), list):
            raise HNClientError("HN search returned an invalid response")

        stories: list[dict[str, Any]] = []
        for hit in payload["hits"][:result_limit]:
            if not isinstance(hit, dict):
                continue
            raw_id = hit.get("objectID")
            if not isinstance(raw_id, (str, int)):
                continue
            try:
                story_id = int(raw_id)
            except ValueError:
                continue
            title = html_to_plain_text(hit.get("title"), limit=500)
            if not title:
                continue
            created_at_i = hit.get("created_at_i")
            stories.append(
                {
                    "id": story_id,
                    "title": title,
                    "author": hit.get("author"),
                    "created_at": (
                        _utc_iso(created_at_i)
                        if isinstance(created_at_i, (int, float))
                        else None
                    ),
                    "url": hit.get("url"),
                    "hn_url": f"https://news.ycombinator.com/item?id={story_id}",
                    "score": hit.get("points"),
                    "descendants": hit.get("num_comments", 0),
                }
            )

        result = {
            "source": "algolia_hn_search_api",
            "untrusted_content": True,
            "discovery_only": True,
            "verification_note": (
                "Refetch selected story IDs with get_hn_story_bundle before citing."
            ),
            "fetched_at": self._now().isoformat().replace("+00:00", "Z"),
            "query": clean_query,
            "stories": stories,
            "metadata": {
                "sort_by": sort_by,
                "requested_max_results": max_results,
                "default_max_results": self.settings.default_search_limit,
                "applied_max_results": result_limit,
                "max_age_days": age_days,
                "min_points": minimum_points,
                "stories_returned": len(stories),
                "total_matches": payload.get("nbHits"),
                "pages_available": payload.get("nbPages"),
            },
        }
        logger.info(
            "hn_search_completed",
            extra={
                "query": clean_query,
                "stories_returned": len(stories),
                "total_matches": payload.get("nbHits"),
                "model_result_bytes": len(json.dumps(result).encode()),
            },
        )
        return result

    async def get_story_bundle(
        self,
        story_id: int,
        *,
        comment_limit: int = 30,
        max_depth: int = 3,
    ) -> dict[str, Any]:
        """Return a story plus a breadth-first, bounded comment tree."""
        try:
            return await asyncio.wait_for(
                self._get_story_bundle(
                    story_id, comment_limit=comment_limit, max_depth=max_depth
                ),
                timeout=self.settings.hn_total_timeout_seconds,
            )
        except TimeoutError as exc:
            raise HNClientError("HN story fetch exceeded its total timeout") from exc

    async def _get_story_bundle(
        self,
        story_id: int,
        *,
        comment_limit: int,
        max_depth: int,
    ) -> dict[str, Any]:
        if story_id <= 0:
            raise ValueError("story_id must be positive")
        applied_limit = min(max(0, comment_limit), self.settings.hard_comment_limit)
        applied_depth = min(max(0, max_depth), self.settings.hard_comment_depth)
        cache: dict[int, dict[str, Any] | None] = {}
        story_item = await self._get_item(story_id, cache)
        if story_item is None:
            result = {
                "source": "official_hacker_news_firebase_api",
                "untrusted_content": True,
                "story_id": story_id,
                "found": False,
                "story": None,
                "comments": [],
                "comment_tree": [],
            }
            logger.info("hn_story_missing", extra={"story_id": story_id})
            return result

        story = self._normalize_story(story_item, include_child_ids=True)
        root_ids = [
            int(value) for value in story_item.get("kids", []) if isinstance(value, int)
        ]
        frontier: list[tuple[int, int]] = [(item_id, 1) for item_id in root_ids]
        flat: list[dict[str, Any]] = []
        records: dict[int, dict[str, Any]] = {}
        requested_comment_items = 0
        known_unvisited = 0

        while frontier and len(flat) < applied_limit and applied_depth > 0:
            current_depth = frontier[0][1]
            same_level: list[tuple[int, int]] = []
            remainder: list[tuple[int, int]] = []
            for entry in frontier:
                (same_level if entry[1] == current_depth else remainder).append(entry)
            remaining_slots = applied_limit - len(flat)
            to_fetch = same_level[:remaining_slots]
            known_unvisited += max(0, len(same_level) - len(to_fetch))
            items = await self._get_items([item_id for item_id, _ in to_fetch], cache)
            requested_comment_items += len(to_fetch)
            next_level: list[tuple[int, int]] = []
            for (_, depth), item in zip(to_fetch, items, strict=True):
                if item is None:
                    continue
                comment = self._normalize_comment(item, depth=depth)
                records[int(comment["id"])] = comment
                flat.append(comment)
                if depth < applied_depth:
                    next_level.extend(
                        (child_id, depth + 1) for child_id in comment["child_ids"]
                    )
                    known_unvisited += comment["child_ids_total"] - len(
                        comment["child_ids"]
                    )
                else:
                    known_unvisited += comment["child_ids_total"]
            frontier = remainder + next_level

        known_unvisited += len(frontier)

        def build_tree(item_id: int) -> dict[str, Any] | None:
            record = records.get(item_id)
            if record is None:
                return None
            node = {key: value for key, value in record.items() if key != "children"}
            node["children"] = [
                child
                for child_id in record["child_ids"]
                if (child := build_tree(child_id)) is not None
            ]
            return node

        tree = [
            node for item_id in root_ids if (node := build_tree(item_id)) is not None
        ]
        flattened = [
            {key: value for key, value in comment.items() if key != "children"}
            for comment in flat
        ]
        descendants = int(story_item.get("descendants", len(flat)) or 0)
        is_truncated = known_unvisited > 0 or descendants > len(flattened)
        result = {
            "source": "official_hacker_news_firebase_api",
            "untrusted_content": True,
            "fetched_at": self._now().isoformat().replace("+00:00", "Z"),
            "found": True,
            "story": story,
            "comments": flattened,
            "comment_tree": tree,
            "truncation": {
                "requested_comment_limit": comment_limit,
                "applied_comment_limit": applied_limit,
                "requested_max_depth": max_depth,
                "applied_max_depth": applied_depth,
                "comment_items_fetched": requested_comment_items,
                "comments_returned": len(flattened),
                "known_unvisited_comment_ids": known_unvisited,
                "truncated": is_truncated,
                "traversal": "breadth_first_preserving_hn_child_order",
                "ordering_note": (
                    "HN child order is preserved; comments have no public vote scores."
                ),
            },
        }
        logger.info(
            "hn_story_bundle_completed",
            extra={
                "story_id": story_id,
                "comment_items_fetched": requested_comment_items,
                "comments_returned": len(flattened),
                "truncated": is_truncated,
                "model_result_bytes": len(json.dumps(result).encode()),
            },
        )
        return result

    async def get_updates(
        self, tracked_item_ids: list[int] | None = None
    ) -> dict[str, Any]:
        """Return recent update hints and refetched tracked intersections."""
        try:
            return await asyncio.wait_for(
                self._get_updates(tracked_item_ids),
                timeout=self.settings.hn_total_timeout_seconds,
            )
        except TimeoutError as exc:
            raise HNClientError("HN updates fetch exceeded its total timeout") from exc

    async def _get_updates(self, tracked_item_ids: list[int] | None) -> dict[str, Any]:
        tracked = set(tracked_item_ids or [])
        if any(item_id <= 0 for item_id in tracked):
            raise ValueError("tracked_item_ids must all be positive")
        if len(tracked) > 500:
            raise ValueError("at most 500 tracked item IDs may be checked")
        payload = await self._get_json("updates.json")
        all_changed_ids = [
            int(value) for value in payload.get("items", []) if isinstance(value, int)
        ]
        intersecting_ids = [
            item_id for item_id in all_changed_ids if item_id in tracked
        ]
        changed_ids = all_changed_ids[:500]
        changed_profiles = payload.get("profiles", [])
        if not isinstance(changed_profiles, list):
            changed_profiles = []
        cache: dict[int, dict[str, Any] | None] = {}
        refetched = await self._get_items(intersecting_ids, cache)
        current_items = [
            self._normalize_update_item(item) for item in refetched if item is not None
        ]
        result = {
            "source": "official_hacker_news_firebase_api",
            "untrusted_content": True,
            "fetched_at": self._now().isoformat().replace("+00:00", "Z"),
            "changed_item_ids": changed_ids,
            "changed_profile_ids": changed_profiles[:100],
            "tracked_intersection_ids": intersecting_ids,
            "refetched_tracked_items": current_items,
            "metadata": {
                "updates_are_hints_only": True,
                "substantive_change_requires_comparison": True,
                "changed_item_ids_total": len(all_changed_ids),
                "changed_item_ids_truncated": len(all_changed_ids) > len(changed_ids),
                "changed_profile_ids_total": len(changed_profiles),
            },
        }
        logger.info(
            "hn_updates_completed",
            extra={
                "changed_items": len(changed_ids),
                "tracked_intersections": len(intersecting_ids),
                "model_result_bytes": len(json.dumps(result).encode()),
            },
        )
        return result

    def _normalize_update_item(self, item: dict[str, Any]) -> dict[str, Any]:
        item_id = int(item["id"])
        return {
            "id": item_id,
            "type": item.get("type"),
            "parent_id": item.get("parent"),
            "author": item.get("by"),
            "created_at": _utc_iso(item.get("time")),
            "title": html_to_plain_text(item.get("title"), limit=500),
            "text": html_to_plain_text(
                item.get("text"), limit=self.settings.comment_text_limit
            ),
            "score": item.get("score"),
            "descendants": item.get("descendants"),
            "child_ids": [
                int(value) for value in item.get("kids", []) if isinstance(value, int)
            ][: self.settings.hard_comment_limit],
            "deleted": bool(item.get("deleted", False)),
            "dead": bool(item.get("dead", False)),
            "hn_url": f"https://news.ycombinator.com/item?id={item_id}",
        }
