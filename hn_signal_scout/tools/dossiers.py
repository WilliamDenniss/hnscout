"""Agent tools for user-scoped living dossier creation and retrieval."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from google.adk.tools import ToolContext
from pydantic import ValidationError

from hn_signal_scout.models import Dossier, InitialResearch, RefreshMetadata
from hn_signal_scout.services.dossier_repository import (
    DossierArtifactError,
    DossierRepository,
    PartialDossierSaveError,
    dossier_filenames,
)
from hn_signal_scout.util.slugs import topic_slug as make_topic_slug

repository = DossierRepository()


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _session_metadata(
    tool_context: ToolContext,
    *,
    slug: str,
    json_version: int,
    markdown_version: int,
    refreshed_at: datetime,
) -> None:
    tool_context.state["current_dossier_slug"] = slug
    tool_context.state["current_dossier_json_version"] = json_version
    tool_context.state["current_dossier_markdown_version"] = markdown_version
    last_refresh_at = refreshed_at.isoformat().replace("+00:00", "Z")
    tool_context.state["current_dossier_last_refresh_at"] = last_refresh_at


def _compact_dossier(dossier: Dossier) -> dict[str, Any]:
    data = dossier.model_dump(mode="json")
    for story in data["stories"]:
        story["findings"] = story["findings"][:5]
        story["inspected_comment_ids"] = story["inspected_comment_ids"][:30]
    limits = {
        "stories": 30,
        "claims": 30,
        "counterarguments": 20,
        "unresolved_questions": 20,
    }
    truncation: dict[str, dict[str, int]] = {}
    for field, limit in limits.items():
        original = len(data[field])
        data[field] = data[field][:limit]
        if field != "stories":
            for evidence in data[field]:
                evidence["summary"] = evidence["summary"][:1_000]
                evidence["source_refs"] = evidence["source_refs"][:10]
        if original > limit:
            truncation[field] = {"total": original, "returned": limit}
    return {"dossier": data, "tool_result_truncation": truncation}


async def create_hn_dossier(
    topic: str,
    user_goal: str,
    initial_research: InitialResearch,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Validate and save a new user-scoped living HN dossier.

    Call only after the user asks to track/save research and after current HN
    evidence has been collected. Every claim, objection, and unresolved question
    must include at least one Hacker News source reference.
    """
    try:
        slug = make_topic_slug(topic)
        research = InitialResearch.model_validate(initial_research)
    except (ValueError, ValidationError) as exc:
        return {"saved": False, "error": f"invalid dossier input: {exc}"}

    try:
        existing = await repository.load_latest(slug, tool_context)
    except Exception as exc:
        return {"saved": False, "error": f"artifact lookup failed: {exc}"}
    if existing is not None:
        return {
            "saved": False,
            "error": (
                f"dossier {slug!r} already exists at JSON version "
                f"{existing.json_version}; load it instead of overwriting it"
            ),
            "topic_slug": slug,
            "existing_json_version": existing.json_version,
        }

    now = _utc_now()
    tracked_ids = list(
        dict.fromkeys(
            research.tracked_story_ids + [story.story_id for story in research.stories]
        )
    )
    dossier = Dossier(
        dossier_id=str(uuid4()),
        topic=" ".join(topic.split()),
        topic_slug=slug,
        user_goal=" ".join(user_goal.split()),
        created_at=now,
        updated_at=now,
        checkpoint_reason="created",
        previous_artifact_version=None,
        thesis=research.thesis,
        watch_queries=list(dict.fromkeys(research.watch_queries)),
        tracked_story_ids=tracked_ids,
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
    try:
        saved = await repository.save(dossier, tool_context)
    except PartialDossierSaveError as exc:
        tool_context.state["current_dossier_slug"] = slug
        tool_context.state["current_dossier_json_version"] = exc.json_version
        tool_context.state["current_dossier_last_refresh_at"] = now.isoformat().replace(
            "+00:00", "Z"
        )
        return {
            "saved": False,
            "partially_saved": True,
            "topic_slug": slug,
            "json_version": exc.json_version,
            "error": str(exc),
        }
    except Exception as exc:
        return {"saved": False, "error": f"artifact save failed: {exc}"}

    _session_metadata(
        tool_context,
        slug=slug,
        json_version=saved.json_version,
        markdown_version=saved.markdown_version,
        refreshed_at=now,
    )
    return {
        "saved": True,
        "topic": dossier.topic,
        "topic_slug": slug,
        "initial_thesis": dossier.thesis.model_dump(mode="json"),
        "json_filename": saved.json_filename,
        "json_version": saved.json_version,
        "markdown_filename": saved.markdown_filename,
        "markdown_version": saved.markdown_version,
    }


async def load_hn_dossier(
    topic_slug: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Load the latest canonical user-scoped dossier by its stable topic slug."""
    try:
        slug = make_topic_slug(topic_slug)
        loaded = await repository.load_latest(slug, tool_context)
    except (ValueError, DossierArtifactError) as exc:
        return {"found": False, "error": str(exc)}
    except Exception as exc:
        return {"found": False, "error": f"artifact load failed: {exc}"}
    if loaded is None:
        return {"found": False, "topic_slug": slug}

    _, markdown_filename = dossier_filenames(slug)
    try:
        markdown_metadata = await tool_context.get_artifact_version(markdown_filename)
    except Exception:
        markdown_metadata = None
    markdown_version = (
        markdown_metadata.version if markdown_metadata is not None else None
    )
    tool_context.state["current_dossier_slug"] = slug
    tool_context.state["current_dossier_json_version"] = loaded.json_version
    if markdown_version is not None:
        tool_context.state["current_dossier_markdown_version"] = markdown_version
    tool_context.state["current_dossier_last_refresh_at"] = (
        loaded.dossier.refresh.last_refresh_at.isoformat().replace("+00:00", "Z")
    )
    compact = _compact_dossier(loaded.dossier)
    return {
        "found": True,
        "json_filename": loaded.filename,
        "json_version": loaded.json_version,
        "markdown_filename": markdown_filename,
        "markdown_version": markdown_version,
        **compact,
    }


async def list_hn_dossiers(tool_context: ToolContext) -> dict[str, Any]:
    """List the current user's HN dossiers across all of their sessions."""
    try:
        summaries = await repository.list_available(tool_context)
    except Exception as exc:
        return {"ok": False, "error": f"artifact listing failed: {exc}"}
    result_limit = 100
    return {
        "ok": True,
        "dossiers": [
            summary.model_dump(mode="json") for summary in summaries[:result_limit]
        ],
        "count": len(summaries),
        "returned": min(len(summaries), result_limit),
        "truncated": len(summaries) > result_limit,
    }
