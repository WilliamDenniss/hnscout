from __future__ import annotations

import json
import logging
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

import pytest
from conftest import ArtifactTestContext
from google.adk.artifacts import InMemoryArtifactService
from google.genai import types

from hn_signal_scout.models import Dossier, InitialResearch, RefreshMetadata
from hn_signal_scout.services.dossier_repository import (
    JSON_MIME_TYPE,
    MARKDOWN_MIME_TYPE,
    DossierArtifactError,
    DossierRepository,
    PartialDossierSaveError,
    dossier_filenames,
)


def make_dossier(initial_research: dict[str, Any]) -> Dossier:
    research = InitialResearch.model_validate(initial_research)
    now = datetime(2026, 8, 29, 20, 0, tzinfo=UTC)
    return Dossier(
        dossier_id="dossier-1",
        topic="hosted coding agents",
        topic_slug="hosted-coding-agents",
        user_goal="Track whether developers are becoming more receptive.",
        created_at=now,
        updated_at=now,
        checkpoint_reason="created",
        thesis=research.thesis,
        watch_queries=research.watch_queries,
        tracked_story_ids=research.tracked_story_ids,
        stories=research.stories,
        claims=research.claims,
        counterarguments=research.counterarguments,
        unresolved_questions=research.unresolved_questions,
        refresh=RefreshMetadata(
            last_scanned_feeds=research.scanned_feeds,
            last_refresh_at=now,
            meaningful_change=True,
            meaningful_change_reason="Initial dossier checkpoint.",
        ),
    )


@pytest.mark.asyncio
async def test_save_load_versions_and_mime_types(
    artifact_context: ArtifactTestContext,
    initial_research: dict[str, Any],
) -> None:
    repository = DossierRepository()
    dossier = make_dossier(initial_research)

    first = await repository.save(dossier, artifact_context)
    second = await repository.save(dossier, artifact_context)
    latest = await repository.load_latest(dossier.topic_slug, artifact_context)
    version_zero = await repository.load_version(
        dossier.topic_slug, 0, artifact_context
    )

    assert (first.json_version, second.json_version) == (0, 1)
    assert (first.markdown_version, second.markdown_version) == (0, 1)
    assert latest is not None and latest.json_version == 1
    assert version_zero is not None and version_zero.dossier == dossier

    json_part = await artifact_context.load_artifact(first.json_filename, version=0)
    markdown_part = await artifact_context.load_artifact(
        first.markdown_filename, version=0
    )
    assert json_part is not None and json_part.inline_data is not None
    assert markdown_part is not None and markdown_part.inline_data is not None
    assert json_part.inline_data.mime_type == JSON_MIME_TYPE
    assert markdown_part.inline_data.mime_type == MARKDOWN_MIME_TYPE
    assert json.loads(json_part.inline_data.data)["schema_version"] == 1
    markdown = markdown_part.inline_data.data.decode()
    assert "JSON checkpoint version: 0" in markdown
    assert "public vote scores" in markdown


@pytest.mark.asyncio
async def test_missing_invalid_json_and_unsupported_schema(
    artifact_context: ArtifactTestContext,
) -> None:
    repository = DossierRepository()
    assert await repository.load_latest("missing", artifact_context) is None
    filename, _ = dossier_filenames("broken")

    await artifact_context.save_artifact(
        filename, types.Part.from_bytes(data=b"{", mime_type=JSON_MIME_TYPE)
    )
    with pytest.raises(DossierArtifactError, match="not valid UTF-8 JSON"):
        await repository.load_latest("broken", artifact_context)

    unsupported, _ = dossier_filenames("unsupported")
    await artifact_context.save_artifact(
        unsupported,
        types.Part.from_bytes(data=b'{"schema_version": 99}', mime_type=JSON_MIME_TYPE),
    )
    with pytest.raises(DossierArtifactError, match="unsupported dossier schema"):
        await repository.load_latest("unsupported", artifact_context)


@pytest.mark.asyncio
async def test_user_scope_crosses_sessions_but_not_users(
    artifact_service: InMemoryArtifactService,
    initial_research: dict[str, Any],
) -> None:
    repository = DossierRepository()
    first_session = ArtifactTestContext(
        service=artifact_service, user_id="user-a", session_id="one"
    )
    second_session = ArtifactTestContext(
        service=artifact_service, user_id="user-a", session_id="two"
    )
    other_user = ArtifactTestContext(
        service=artifact_service, user_id="user-b", session_id="one"
    )
    dossier = make_dossier(initial_research)

    await repository.save(dossier, first_session)

    assert await repository.load_latest(dossier.topic_slug, second_session) is not None
    assert await repository.load_latest(dossier.topic_slug, other_user) is None
    assert await repository.list_available(other_user) == []


@pytest.mark.asyncio
async def test_listing_succeeds_when_repository_info_logging_is_enabled(
    artifact_context: ArtifactTestContext,
    initial_research: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    repository = DossierRepository()
    dossier = make_dossier(initial_research)
    await repository.save(dossier, artifact_context)
    caplog.set_level(logging.INFO, logger="hn_signal_scout.services.dossier_repository")

    summaries = await repository.list_available(artifact_context)

    assert [summary.topic_slug for summary in summaries] == [dossier.topic_slug]
    loaded_record = next(
        record
        for record in caplog.records
        if record.message == "dossier_artifact_loaded"
    )
    assert loaded_record.artifact_filename == (
        "user:hn-dossier-hosted-coding-agents.json"
    )


class FailMarkdownContext(ArtifactTestContext):
    async def save_artifact(
        self,
        filename: str,
        artifact: types.Part,
        custom_metadata: dict[str, Any] | None = None,
    ) -> int:
        if filename.endswith(".md"):
            raise OSError("storage unavailable")
        return await super().save_artifact(filename, artifact, custom_metadata)


@pytest.mark.asyncio
async def test_partial_save_surfaces_authoritative_json_version(
    artifact_service: InMemoryArtifactService,
    initial_research: dict[str, Any],
) -> None:
    repository = DossierRepository()
    context = FailMarkdownContext(service=artifact_service)

    with pytest.raises(PartialDossierSaveError) as caught:
        await repository.save(make_dossier(initial_research), context)

    assert caught.value.json_version == 0
    loaded = await repository.load_latest("hosted-coding-agents", context)
    assert loaded is not None and loaded.json_version == 0


@pytest.mark.asyncio
async def test_deterministic_json_bytes(
    artifact_context: ArtifactTestContext,
    initial_research: dict[str, Any],
) -> None:
    repository = DossierRepository()
    dossier = make_dossier(deepcopy(initial_research))
    first = await repository.save(dossier, artifact_context)
    second = await repository.save(dossier, artifact_context)

    first_part = await artifact_context.load_artifact(first.json_filename, 0)
    second_part = await artifact_context.load_artifact(second.json_filename, 1)
    assert first_part is not None and first_part.inline_data is not None
    assert second_part is not None and second_part.inline_data is not None
    assert first_part.inline_data.data == second_part.inline_data.data
