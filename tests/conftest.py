from __future__ import annotations

import json
from collections.abc import MutableMapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from google.adk.artifacts import InMemoryArtifactService
from google.genai import types


@pytest.fixture
def hn_payloads() -> dict[str, Any]:
    path = Path(__file__).parent / "fixtures" / "hn" / "api.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def hn_transport(hn_payloads: dict[str, Any]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        key = request.url.path.removeprefix("/v0/")
        if key not in hn_payloads:
            return httpx.Response(404, json={"error": "not found"})
        if hn_payloads[key] is None:
            return httpx.Response(200, content=b"null")
        return httpx.Response(200, json=hn_payloads[key])

    return httpx.MockTransport(handler)


@dataclass
class ArtifactTestContext:
    service: InMemoryArtifactService
    app_name: str = "hn_signal_scout"
    user_id: str = "user-a"
    session_id: str = "session-a"
    state: MutableMapping[str, Any] = field(default_factory=dict)

    async def save_artifact(
        self,
        filename: str,
        artifact: types.Part,
        custom_metadata: dict[str, Any] | None = None,
    ) -> int:
        return await self.service.save_artifact(
            app_name=self.app_name,
            user_id=self.user_id,
            session_id=self.session_id,
            filename=filename,
            artifact=artifact,
            custom_metadata=custom_metadata,
        )

    async def load_artifact(
        self, filename: str, version: int | None = None
    ) -> types.Part | None:
        return await self.service.load_artifact(
            app_name=self.app_name,
            user_id=self.user_id,
            session_id=self.session_id,
            filename=filename,
            version=version,
        )

    async def get_artifact_version(
        self, filename: str, version: int | None = None
    ) -> Any:
        return await self.service.get_artifact_version(
            app_name=self.app_name,
            user_id=self.user_id,
            session_id=self.session_id,
            filename=filename,
            version=version,
        )

    async def list_artifacts(self) -> list[str]:
        return await self.service.list_artifact_keys(
            app_name=self.app_name,
            user_id=self.user_id,
            session_id=self.session_id,
        )


@pytest.fixture
def artifact_service() -> InMemoryArtifactService:
    return InMemoryArtifactService()


@pytest.fixture
def artifact_context(
    artifact_service: InMemoryArtifactService,
) -> ArtifactTestContext:
    return ArtifactTestContext(service=artifact_service)


@pytest.fixture
def initial_research() -> dict[str, Any]:
    fetched_at = "2026-08-29T19:05:00Z"
    story_url = "https://news.ycombinator.com/item?id=1"
    comment_url = "https://news.ycombinator.com/item?id=11"
    return {
        "thesis": {
            "summary": "Discussion is shifting toward runtime infrastructure.",
            "confidence": 0.61,
            "confidence_rationale": (
                "One thread contains both support and disagreement."
            ),
        },
        "watch_queries": ["coding agents", "agent sandbox"],
        "tracked_story_ids": [1],
        "stories": [
            {
                "story_id": 1,
                "title": "Agent and sandbox research",
                "hn_url": story_url,
                "article_url": "https://example.test/agents",
                "author": "alice",
                "score": 120,
                "descendants": 4,
                "created_at": "2026-08-29T16:13:20Z",
                "fetched_at": fetched_at,
                "feeds": ["top", "best"],
                "findings": ["Reproducibility is a recurring concern."],
                "inspected_comment_ids": [11, 12],
            }
        ],
        "claims": [
            {
                "id": "claim-runtime",
                "summary": "Hosted sandboxes improve reproducibility.",
                "status": "supported",
                "source_refs": [
                    {
                        "story_id": 1,
                        "comment_id": 11,
                        "url": comment_url,
                        "fetched_at": fetched_at,
                    }
                ],
            }
        ],
        "counterarguments": [
            {
                "id": "counter-security",
                "summary": "Remote execution expands the security boundary.",
                "status": "contested",
                "source_refs": [
                    {
                        "story_id": 1,
                        "comment_id": 11,
                        "url": comment_url,
                        "fetched_at": fetched_at,
                    }
                ],
            }
        ],
        "unresolved_questions": [
            {
                "id": "question-adoption",
                "summary": "Will reproducibility outweigh control concerns?",
                "status": "unresolved",
                "source_refs": [
                    {
                        "story_id": 1,
                        "comment_id": None,
                        "url": story_url,
                        "fetched_at": fetched_at,
                    }
                ],
            }
        ],
        "scanned_feeds": ["top", "new", "best"],
    }
