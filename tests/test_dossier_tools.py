from __future__ import annotations

from typing import Any

import pytest
from conftest import ArtifactTestContext
from google.adk.artifacts import InMemoryArtifactService

from hn_signal_scout.tools.dossiers import (
    create_hn_dossier,
    list_hn_dossiers,
    load_hn_dossier,
)


@pytest.mark.asyncio
async def test_create_then_load_in_new_session(
    artifact_service: InMemoryArtifactService,
    initial_research: dict[str, Any],
) -> None:
    first = ArtifactTestContext(service=artifact_service, session_id="one")
    second = ArtifactTestContext(service=artifact_service, session_id="two")

    created = await create_hn_dossier(
        "Hosted Coding Agents",
        "Track whether developers are becoming more receptive.",
        initial_research,
        first,  # type: ignore[arg-type]
    )
    loaded = await load_hn_dossier(
        "hosted-coding-agents",
        second,  # type: ignore[arg-type]
    )
    listed = await list_hn_dossiers(second)  # type: ignore[arg-type]

    assert created["saved"] is True
    assert created["json_version"] == 0
    assert created["markdown_version"] == 0
    assert first.state == {
        "current_dossier_slug": "hosted-coding-agents",
        "current_dossier_json_version": 0,
        "current_dossier_markdown_version": 0,
        "current_dossier_last_refresh_at": first.state[
            "current_dossier_last_refresh_at"
        ],
    }
    assert loaded["found"] is True
    assert loaded["dossier"]["thesis"]["confidence"] == 0.61
    assert second.state["current_dossier_slug"] == "hosted-coding-agents"
    assert listed["count"] == 1
    assert listed["dossiers"][0]["topic_slug"] == "hosted-coding-agents"


@pytest.mark.asyncio
async def test_create_rejects_invalid_evidence_and_existing_dossier(
    artifact_context: ArtifactTestContext,
    initial_research: dict[str, Any],
) -> None:
    invalid = {**initial_research, "claims": []}
    rejected = await create_hn_dossier(
        "hosted agents",
        "track this",
        invalid,
        artifact_context,  # type: ignore[arg-type]
    )
    assert rejected["saved"] is False
    assert "invalid dossier input" in rejected["error"]

    first = await create_hn_dossier(
        "hosted agents",
        "track this",
        initial_research,
        artifact_context,  # type: ignore[arg-type]
    )
    duplicate = await create_hn_dossier(
        "hosted agents",
        "track this",
        initial_research,
        artifact_context,  # type: ignore[arg-type]
    )
    assert first["saved"] is True
    assert duplicate["saved"] is False
    assert duplicate["existing_json_version"] == 0
