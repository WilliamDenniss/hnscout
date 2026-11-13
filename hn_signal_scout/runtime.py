"""Programmatic Runner construction for embedding and production deployment."""

from __future__ import annotations

import os
from pathlib import Path

from google.adk.artifacts import (
    BaseArtifactService,
    GcsArtifactService,
    InMemoryArtifactService,
)
from google.adk.cli.utils.service_factory import create_session_service_from_options
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService, InMemorySessionService

from hn_signal_scout.agent import app
from hn_signal_scout.config import settings

_AGENT_DIR = Path(__file__).resolve().parent


def build_artifact_service() -> BaseArtifactService:
    """Use GCS when configured; otherwise use ephemeral local-test storage."""
    bucket = os.getenv("HN_SCOUT_GCS_BUCKET")
    if bucket:
        return GcsArtifactService(bucket_name=bucket)
    return InMemoryArtifactService()


def build_session_service() -> BaseSessionService:
    """Use SESSION_SERVICE_URI when configured; otherwise use in-memory storage."""
    uri = os.getenv("SESSION_SERVICE_URI", "").strip()
    if uri:
        return create_session_service_from_options(
            base_dir=_AGENT_DIR,
            session_service_uri=uri,
            use_local_storage=False,
        )
    return InMemorySessionService()


def build_runner(
    *,
    artifact_service: BaseArtifactService | None = None,
    session_service: BaseSessionService | None = None,
) -> Runner:
    """Build a Runner with explicit artifact and session services."""
    return Runner(
        app=app,
        app_name=settings.app_name,
        artifact_service=artifact_service or build_artifact_service(),
        session_service=session_service or build_session_service(),
    )
