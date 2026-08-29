"""Runtime configuration with conservative data-shaping defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Settings:
    # ADK's directory loader uses the agent directory name as app_name.
    app_name: str = "app"
    model: str = "gemini-2.5-flash"
    hn_base_url: str = "https://hacker-news.firebaseio.com/v0"
    hn_total_timeout_seconds: float = 20.0
    hn_request_timeout_seconds: float = 8.0
    hn_concurrency: int = 10
    hn_retry_attempts: int = 3
    default_comment_limit: int = 30
    hard_comment_limit: int = 100
    default_comment_depth: int = 3
    hard_comment_depth: int = 5
    comment_text_limit: int = 800
    hard_story_limit: int = 100

    @classmethod
    def from_env(cls) -> Settings:
        """Load the small set of settings intended for operator control."""
        defaults = cls()
        return cls(
            app_name=os.getenv("HN_SCOUT_APP_NAME", defaults.app_name),
            model=os.getenv("HN_SCOUT_MODEL", defaults.model),
            hn_base_url=os.getenv("HN_SCOUT_HN_BASE_URL", defaults.hn_base_url).rstrip(
                "/"
            ),
        )


settings = Settings.from_env()
