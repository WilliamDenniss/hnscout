"""Runtime configuration with conservative data-shaping defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _env_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer.") from exc
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}.")
    return value


@dataclass(frozen=True, slots=True)
class Settings:
    # ADK's directory loader uses the agent directory name as app_name.
    app_name: str = "hn_signal_scout"
    model: str = "gemini-2.5-flash"
    hn_base_url: str = "https://hacker-news.firebaseio.com/v0"
    hn_search_base_url: str = "https://hn.algolia.com/api/v1"
    hn_total_timeout_seconds: float = 20.0
    hn_request_timeout_seconds: float = 8.0
    hn_concurrency: int = 10
    hn_retry_attempts: int = 3
    default_comment_limit: int = 30
    hard_comment_limit: int = 100
    default_comment_depth: int = 3
    hard_comment_depth: int = 5
    comment_text_limit: int = 800
    default_story_limit: int = 75
    hard_story_limit: int = 200
    scan_candidate_multiplier: int = 4
    hard_scan_candidate_limit: int = 500
    default_search_limit: int = 50
    hard_search_limit: int = 100
    hard_search_age_days: int = 365

    @classmethod
    def from_env(cls) -> Settings:
        """Load the small set of settings intended for operator control."""
        defaults = cls()
        default_story_limit = _env_int(
            "HN_SCOUT_DEFAULT_STORY_LIMIT",
            defaults.default_story_limit,
            minimum=1,
            maximum=500,
        )
        hard_story_limit = _env_int(
            "HN_SCOUT_HARD_STORY_LIMIT",
            defaults.hard_story_limit,
            minimum=1,
            maximum=500,
        )
        default_search_limit = _env_int(
            "HN_SCOUT_DEFAULT_SEARCH_LIMIT",
            defaults.default_search_limit,
            minimum=1,
            maximum=500,
        )
        hard_search_limit = _env_int(
            "HN_SCOUT_HARD_SEARCH_LIMIT",
            defaults.hard_search_limit,
            minimum=1,
            maximum=500,
        )
        hard_scan_candidate_limit = _env_int(
            "HN_SCOUT_HARD_SCAN_CANDIDATE_LIMIT",
            defaults.hard_scan_candidate_limit,
            minimum=1,
            maximum=1_000,
        )
        if default_story_limit > hard_story_limit:
            raise RuntimeError(
                "HN_SCOUT_DEFAULT_STORY_LIMIT cannot exceed HN_SCOUT_HARD_STORY_LIMIT."
            )
        if default_search_limit > hard_search_limit:
            raise RuntimeError(
                "HN_SCOUT_DEFAULT_SEARCH_LIMIT cannot exceed "
                "HN_SCOUT_HARD_SEARCH_LIMIT."
            )
        if hard_scan_candidate_limit < hard_story_limit:
            raise RuntimeError(
                "HN_SCOUT_HARD_SCAN_CANDIDATE_LIMIT cannot be lower than "
                "HN_SCOUT_HARD_STORY_LIMIT."
            )
        return cls(
            model=os.getenv("HN_SCOUT_MODEL", defaults.model),
            hn_base_url=os.getenv("HN_SCOUT_HN_BASE_URL", defaults.hn_base_url).rstrip(
                "/"
            ),
            hn_search_base_url=os.getenv(
                "HN_SCOUT_HN_SEARCH_BASE_URL", defaults.hn_search_base_url
            ).rstrip("/"),
            default_story_limit=default_story_limit,
            hard_story_limit=hard_story_limit,
            scan_candidate_multiplier=_env_int(
                "HN_SCOUT_SCAN_CANDIDATE_MULTIPLIER",
                defaults.scan_candidate_multiplier,
                minimum=1,
                maximum=10,
            ),
            hard_scan_candidate_limit=hard_scan_candidate_limit,
            default_search_limit=default_search_limit,
            hard_search_limit=hard_search_limit,
        )


settings = Settings.from_env()
