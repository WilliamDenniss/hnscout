"""Programmatic Runner construction for embedding and production deployment."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse

from google.adk.agents.llm_agent import LlmAgent
from google.adk.artifacts import (
    BaseArtifactService,
    GcsArtifactService,
    InMemoryArtifactService,
)
from google.adk.cli.utils.service_factory import (
    create_artifact_service_from_options,
    create_memory_service_from_options,
    create_session_service_from_options,
)
from google.adk.memory import BaseMemoryService, InMemoryMemoryService
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService, InMemorySessionService

from hn_signal_scout.agent import app
from hn_signal_scout.config import settings

_AGENT_DIR = Path(__file__).resolve().parent


def _validate_artifact_service_uri(raw: str) -> str:
    parsed = urlparse(raw)
    if parsed.scheme == "gs":
        if (
            not parsed.netloc
            or parsed.username
            or parsed.password
            or parsed.path not in {"", "/"}
            or parsed.params
            or parsed.query
            or parsed.fragment
        ):
            raise RuntimeError(
                "ARTIFACT_SERVICE_URI with scheme gs:// must specify only a "
                "bucket name (for example, gs://my-bucket)."
            )
        return f"gs://{parsed.netloc}"
    return raw


def build_artifact_service() -> BaseArtifactService:
    """Use ARTIFACT_SERVICE_URI or HN_SCOUT_GCS_BUCKET; else in-memory."""
    uri = os.getenv("ARTIFACT_SERVICE_URI", "").strip()
    if uri:
        return create_artifact_service_from_options(
            base_dir=_AGENT_DIR,
            artifact_service_uri=_validate_artifact_service_uri(uri),
            strict_uri=True,
            use_local_storage=False,
        )
    bucket = os.getenv("HN_SCOUT_GCS_BUCKET", "").strip()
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


def build_memory_service() -> BaseMemoryService:
    """Use MEMORY_SERVICE_URI when configured; otherwise use in-memory storage."""
    uri = os.getenv("MEMORY_SERVICE_URI", "").strip()
    if uri:
        return create_memory_service_from_options(
            base_dir=_AGENT_DIR,
            memory_service_uri=uri,
        )
    return InMemoryMemoryService()


def build_runner(
    *,
    artifact_service: BaseArtifactService | None = None,
    session_service: BaseSessionService | None = None,
    memory_service: BaseMemoryService | None = None,
) -> Runner:
    """Build a Runner with explicit artifact, session, and memory services."""
    if default_llm_model := os.getenv("DEFAULT_LLM_MODEL", "").strip():
        LlmAgent.set_default_model(default_llm_model)
    return Runner(
        app=app,
        app_name=settings.app_name,
        artifact_service=artifact_service or build_artifact_service(),
        session_service=session_service or build_session_service(),
        memory_service=memory_service or build_memory_service(),
    )
