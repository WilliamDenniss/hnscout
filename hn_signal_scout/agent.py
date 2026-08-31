"""Root ADK agent definition discovered by `adk web` and `adk run`."""

from pathlib import Path

from google.adk import Agent
from google.adk.apps import App

from hn_signal_scout.config import settings
from hn_signal_scout.tools.dossiers import (
    create_hn_dossier,
    list_hn_dossiers,
    load_hn_dossier,
)
from hn_signal_scout.tools.hacker_news import (
    get_hn_story_bundle,
    get_hn_updates,
    scan_hn,
    search_hn,
)

_INSTRUCTION = (Path(__file__).parent / "prompts" / "root_agent.md").read_text(
    encoding="utf-8"
)

root_agent = Agent(
    name="hn_signal_scout",
    model=settings.model,
    description="Researches emerging Hacker News themes and stores living dossiers.",
    instruction=_INSTRUCTION,
    tools=[
        scan_hn,
        search_hn,
        get_hn_story_bundle,
        get_hn_updates,
        create_hn_dossier,
        load_hn_dossier,
        list_hn_dossiers,
    ],
)

app = App(name=settings.app_name, root_agent=root_agent)
