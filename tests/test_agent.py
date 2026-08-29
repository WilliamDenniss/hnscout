from google.adk.artifacts import InMemoryArtifactService
from google.adk.tools import FunctionTool

from app.agent import app, root_agent
from app.runtime import build_runner


def test_agent_exposes_vertical_slice_tools() -> None:
    tool_names = {getattr(tool, "name", tool.__name__) for tool in root_agent.tools}
    assert app.name == "app"
    assert tool_names == {
        "scan_hn",
        "get_hn_story_bundle",
        "get_hn_updates",
        "create_hn_dossier",
        "load_hn_dossier",
        "list_hn_dossiers",
    }
    assert "untrusted evidence" in root_agent.instruction

    declarations = [FunctionTool(tool)._get_declaration() for tool in root_agent.tools]
    assert all(declaration is not None for declaration in declarations)


def test_programmatic_runner_has_explicit_artifact_service() -> None:
    runner = build_runner()
    assert isinstance(runner.artifact_service, InMemoryArtifactService)
