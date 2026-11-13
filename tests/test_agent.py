from types import SimpleNamespace
from unittest.mock import MagicMock

import google.cloud.storage
import pytest
from google.adk.agents.llm_agent import LlmAgent
from google.adk.artifacts import GcsArtifactService, InMemoryArtifactService
from google.adk.events.event import Event
from google.adk.memory import InMemoryMemoryService
from google.adk.memory.vertex_ai_memory_bank_service import VertexAiMemoryBankService
from google.adk.sessions import InMemorySessionService
from google.adk.sessions.vertex_ai_session_service import VertexAiSessionService
from google.adk.tools import BaseTool, FunctionTool
from google.adk.tools.load_memory_tool import LoadMemoryTool
from google.adk.tools.preload_memory_tool import PreloadMemoryTool
from google.genai import types

from hn_signal_scout.agent import _save_turn_to_memory, app, root_agent
from hn_signal_scout.runtime import build_runner


def test_agent_exposes_vertical_slice_tools() -> None:
    tool_names = {
        getattr(tool, "name", getattr(tool, "__name__", ""))
        for tool in root_agent.tools
    }
    assert app.name == "hn_signal_scout"
    assert root_agent.model == ""
    assert root_agent.canonical_model.model == LlmAgent.DEFAULT_MODEL
    assert tool_names == {
        "scan_hn",
        "search_hn",
        "get_hn_story_bundle",
        "get_hn_updates",
        "create_hn_dossier",
        "load_hn_dossier",
        "list_hn_dossiers",
        "preload_memory",
        "load_memory",
    }
    assert "untrusted evidence" in root_agent.instruction
    assert "`<PAST_CONVERSATIONS>`" in root_agent.instruction
    assert "`load_memory`" in root_agent.instruction
    assert root_agent.after_agent_callback is _save_turn_to_memory

    assert any(isinstance(tool, PreloadMemoryTool) for tool in root_agent.tools)
    assert any(isinstance(tool, LoadMemoryTool) for tool in root_agent.tools)

    callable_declarations = [
        (tool if isinstance(tool, BaseTool) else FunctionTool(tool))._get_declaration()
        for tool in root_agent.tools
        if not isinstance(tool, PreloadMemoryTool)
    ]
    assert all(declaration is not None for declaration in callable_declarations)


def test_create_dossier_exposes_typed_initial_research_schema() -> None:
    create_tool = next(
        tool
        for tool in root_agent.tools
        if getattr(tool, "name", tool.__name__) == "create_hn_dossier"
    )
    declaration = FunctionTool(create_tool)._get_declaration()

    assert declaration is not None
    schema = declaration.parameters_json_schema
    assert schema is not None
    initial_research = schema["properties"]["initial_research"]
    assert initial_research == {"$ref": "#/$defs/InitialResearch"}

    research_schema = schema["$defs"]["InitialResearch"]
    assert set(research_schema["properties"]) == {
        "thesis",
        "watch_queries",
        "tracked_story_ids",
        "stories",
        "claims",
        "counterarguments",
        "unresolved_questions",
        "scanned_feeds",
    }
    assert research_schema.get("additionalProperties") is not True


def test_programmatic_runner_has_explicit_artifact_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ARTIFACT_SERVICE_URI", raising=False)
    monkeypatch.delenv("DEFAULT_LLM_MODEL", raising=False)
    monkeypatch.delenv("HN_SCOUT_GCS_BUCKET", raising=False)
    monkeypatch.delenv("SESSION_SERVICE_URI", raising=False)
    monkeypatch.delenv("MEMORY_SERVICE_URI", raising=False)
    runner = build_runner()
    assert isinstance(runner.artifact_service, InMemoryArtifactService)
    assert isinstance(runner.session_service, InMemorySessionService)
    assert isinstance(runner.memory_service, InMemoryMemoryService)


def test_programmatic_runner_applies_default_llm_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEFAULT_LLM_MODEL", "gemini-2.5-pro")
    try:
        build_runner()
        assert root_agent.canonical_model.model == "gemini-2.5-pro"
    finally:
        LlmAgent.set_default_model(LlmAgent.DEFAULT_MODEL)


def test_programmatic_runner_uses_artifact_service_uri(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_client = MagicMock()
    monkeypatch.setattr(google.cloud.storage, "Client", lambda **_: mock_client)
    monkeypatch.setenv("ARTIFACT_SERVICE_URI", "gs://test-dossier-artifacts/")

    runner = build_runner()

    assert isinstance(runner.artifact_service, GcsArtifactService)
    assert runner.artifact_service.bucket_name == "test-dossier-artifacts"
    mock_client.bucket.assert_called_once_with("test-dossier-artifacts")


def test_programmatic_runner_uses_session_service_uri(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "SESSION_SERVICE_URI",
        "agentengine://projects/test-project/locations/us-central1/"
        "reasoningEngines/12345",
    )
    runner = build_runner()
    assert isinstance(runner.session_service, VertexAiSessionService)
    assert runner.session_service._project == "test-project"
    assert runner.session_service._location == "us-central1"
    assert runner.session_service._agent_engine_id == "12345"


def test_programmatic_runner_uses_memory_service_uri(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "MEMORY_SERVICE_URI",
        "agentengine://projects/test-project/locations/us-central1/"
        "reasoningEngines/12345",
    )
    runner = build_runner()
    assert isinstance(runner.memory_service, VertexAiMemoryBankService)
    assert runner.memory_service._project == "test-project"
    assert runner.memory_service._location == "us-central1"
    assert runner.memory_service._agent_engine_id == "12345"


async def test_save_turn_to_memory_persists_current_turn_for_user_recall(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SESSION_SERVICE_URI", raising=False)
    monkeypatch.delenv("MEMORY_SERVICE_URI", raising=False)
    runner = build_runner()
    assert runner.memory_service is not None

    session = await runner.session_service.create_session(
        app_name=runner.app_name,
        user_id="user-1",
    )
    stale_event = Event(
        invocation_id="inv-old",
        author="user",
        content=types.Content(
            role="user",
            parts=[types.Part.from_text(text="Unrelated earlier topic")],
        ),
    )
    current_event = Event(
        invocation_id="inv-current",
        author="user",
        content=types.Content(
            role="user",
            parts=[
                types.Part.from_text(
                    text="We run Postgres and Kubernetes on bare metal."
                )
            ],
        ),
    )
    await runner.session_service.append_event(session, stale_event)
    await runner.session_service.append_event(session, current_event)

    async def add_events_to_memory(*, events: list[Event]) -> None:
        assert runner.memory_service is not None
        await runner.memory_service.add_events_to_memory(
            app_name=session.app_name,
            user_id=session.user_id,
            session_id=session.id,
            events=events,
        )

    context = SimpleNamespace(
        invocation_id="inv-current",
        session=session,
        add_events_to_memory=add_events_to_memory,
    )
    await _save_turn_to_memory(context)

    recalled = await runner.memory_service.search_memory(
        app_name=runner.app_name,
        user_id="user-1",
        query="Postgres Kubernetes",
    )
    other_user = await runner.memory_service.search_memory(
        app_name=runner.app_name,
        user_id="user-2",
        query="Postgres Kubernetes",
    )
    unrelated = await runner.memory_service.search_memory(
        app_name=runner.app_name,
        user_id="user-1",
        query="Unrelated earlier",
    )

    assert len(recalled.memories) == 1
    assert other_user.memories == []
    assert unrelated.memories == []
