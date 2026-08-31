"""Programmatic Runner construction for embedding and production deployment."""

from __future__ import annotations

import os

from google.adk.artifacts import (
    BaseArtifactService,
    GcsArtifactService,
    InMemoryArtifactService,
)
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService, InMemorySessionService

from hn_signal_scout.agent import app
from hn_signal_scout.config import settings


def build_artifact_service() -> BaseArtifactService:
    """Use GCS when configured; otherwise use ephemeral local-test storage."""
    bucket = os.getenv("HN_SCOUT_GCS_BUCKET")
    if bucket:
        return GcsArtifactService(bucket_name=bucket)
    return InMemoryArtifactService()


def build_runner(
    *,
    artifact_service: BaseArtifactService | None = None,
    session_service: BaseSessionService | None = None,
) -> Runner:
    """Build a Runner with an explicit artifact service."""
    return Runner(
        app=app,
        app_name=settings.app_name,
        artifact_service=artifact_service or build_artifact_service(),
        session_service=session_service or InMemorySessionService(),
    )
