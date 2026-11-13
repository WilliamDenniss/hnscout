"""Root ADK agent definition discovered by `adk web` and `adk run`."""

import logging
from pathlib import Path

from google.adk import Agent
from google.adk.agents.callback_context import CallbackContext
from google.adk.apps import App
from google.adk.tools.load_memory_tool import LoadMemoryTool
from google.adk.tools.preload_memory_tool import PreloadMemoryTool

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

logger = logging.getLogger(__name__)

_INSTRUCTION = (Path(__file__).parent / "prompts" / "root_agent.md").read_text(
    encoding="utf-8"
)
_preload_memory_tool = PreloadMemoryTool()
_load_memory_tool = LoadMemoryTool()


async def _save_turn_to_memory(callback_context: CallbackContext) -> None:
    turn_events = [
        event
        for event in callback_context.session.events
        if event.invocation_id == callback_context.invocation_id
    ]
    if not turn_events:
        return
    try:
        await callback_context.add_events_to_memory(events=turn_events)
    except NotImplementedError:
        try:
            await callback_context.add_session_to_memory()
        except ValueError:
            return
        except Exception:
            logger.warning("Failed to save session to memory.", exc_info=True)
    except ValueError:
        return
    except Exception:
        logger.warning("Failed to save turn events to memory.", exc_info=True)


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
        _preload_memory_tool,
        _load_memory_tool,
    ],
    after_agent_callback=_save_turn_to_memory,
)

app = App(name=settings.app_name, root_agent=root_agent)
