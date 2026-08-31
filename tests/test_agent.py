from google.adk.artifacts import InMemoryArtifactService
from google.adk.tools import FunctionTool

from hn_signal_scout.agent import app, root_agent
from hn_signal_scout.runtime import build_runner


def test_agent_exposes_vertical_slice_tools() -> None:
    tool_names = {getattr(tool, "name", tool.__name__) for tool in root_agent.tools}
    assert app.name == "hn_signal_scout"
    assert tool_names == {
        "scan_hn",
        "search_hn",
        "get_hn_story_bundle",
        "get_hn_updates",
        "create_hn_dossier",
        "load_hn_dossier",
        "list_hn_dossiers",
    }
    assert "untrusted evidence" in root_agent.instruction

    declarations = [FunctionTool(tool)._get_declaration() for tool in root_agent.tools]
    assert all(declaration is not None for declaration in declarations)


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


def test_programmatic_runner_has_explicit_artifact_service() -> None:
    runner = build_runner()
    assert isinstance(runner.artifact_service, InMemoryArtifactService)
