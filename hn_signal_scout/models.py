"""Typed models at the HN and artifact persistence boundaries."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceRef(StrictModel):
    story_id: int = Field(gt=0)
    comment_id: int | None = Field(default=None, gt=0)
    url: str
    fetched_at: datetime

    @field_validator("url")
    @classmethod
    def require_hn_item_url(cls, value: str) -> str:
        prefix = "https://news.ycombinator.com/item?id="
        if not value.startswith(prefix) or not value.removeprefix(prefix).isdigit():
            raise ValueError("source URL must be a Hacker News item URL")
        return value

    @model_validator(mode="after")
    def source_url_matches_item_id(self) -> SourceRef:
        linked_item_id = int(self.url.rsplit("=", maxsplit=1)[1])
        expected_item_id = self.comment_id or self.story_id
        if linked_item_id != expected_item_id:
            raise ValueError("source URL item ID does not match the source reference")
        return self


EvidenceStatus = Literal["supported", "contested", "invalidated", "unresolved"]


class EvidenceItem(StrictModel):
    id: str = Field(min_length=1, max_length=100)
    summary: str = Field(min_length=1, max_length=2_000)
    status: EvidenceStatus
    source_refs: list[SourceRef] = Field(min_length=1, max_length=20)


class Thesis(StrictModel):
    summary: str = Field(min_length=1, max_length=4_000)
    confidence: float = Field(ge=0.0, le=1.0)
    confidence_rationale: str = Field(min_length=1, max_length=2_000)


class TrackedStory(StrictModel):
    story_id: int = Field(gt=0)
    title: str = Field(min_length=1, max_length=500)
    hn_url: str
    article_url: str | None = None
    author: str | None = None
    score: int | None = Field(default=None, ge=0)
    descendants: int | None = Field(default=None, ge=0)
    created_at: datetime | None = None
    fetched_at: datetime
    feeds: list[Literal["top", "new", "best", "ask", "show"]] = Field(
        default_factory=list, max_length=5
    )
    findings: list[str] = Field(default_factory=list, max_length=20)
    inspected_comment_ids: list[int] = Field(default_factory=list, max_length=100)

    @field_validator("hn_url")
    @classmethod
    def require_hn_story_url(cls, value: str) -> str:
        prefix = "https://news.ycombinator.com/item?id="
        if not value.startswith(prefix) or not value.removeprefix(prefix).isdigit():
            raise ValueError("hn_url must be a Hacker News item URL")
        return value

    @model_validator(mode="after")
    def story_url_matches_story_id(self) -> TrackedStory:
        if int(self.hn_url.rsplit("=", maxsplit=1)[1]) != self.story_id:
            raise ValueError("hn_url item ID does not match story_id")
        return self


class RefreshMetadata(StrictModel):
    last_scanned_feeds: list[Literal["top", "new", "best", "ask", "show"]]
    last_refresh_at: datetime
    meaningful_change: bool
    meaningful_change_reason: str


class Dossier(StrictModel):
    schema_version: Literal[1] = 1
    dossier_id: str = Field(min_length=1)
    topic: str = Field(min_length=1, max_length=300)
    topic_slug: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    user_goal: str = Field(min_length=1, max_length=2_000)
    created_at: datetime
    updated_at: datetime
    checkpoint_reason: Literal["created", "meaningful_change", "explicit_checkpoint"]
    previous_artifact_version: int | None = Field(default=None, ge=0)
    thesis: Thesis
    watch_queries: list[str] = Field(min_length=1, max_length=20)
    tracked_story_ids: list[int] = Field(max_length=100)
    stories: list[TrackedStory] = Field(max_length=100)
    claims: list[EvidenceItem] = Field(max_length=100)
    counterarguments: list[EvidenceItem] = Field(max_length=100)
    unresolved_questions: list[EvidenceItem] = Field(max_length=100)
    new_since_previous: list[EvidenceItem] = Field(default_factory=list, max_length=100)
    changed_since_previous: list[EvidenceItem] = Field(
        default_factory=list, max_length=100
    )
    removed_or_invalidated: list[EvidenceItem] = Field(
        default_factory=list, max_length=100
    )
    refresh: RefreshMetadata


class InitialResearch(StrictModel):
    thesis: Thesis
    watch_queries: list[str] = Field(min_length=1, max_length=20)
    tracked_story_ids: list[int] = Field(max_length=100)
    stories: list[TrackedStory] = Field(max_length=100)
    claims: list[EvidenceItem] = Field(min_length=1, max_length=100)
    counterarguments: list[EvidenceItem] = Field(default_factory=list, max_length=100)
    unresolved_questions: list[EvidenceItem] = Field(
        default_factory=list, max_length=100
    )
    scanned_feeds: list[Literal["top", "new", "best", "ask", "show"]] = Field(
        min_length=1, max_length=5
    )


class LoadedDossier(StrictModel):
    dossier: Dossier
    json_version: int
    filename: str


class SavedDossier(StrictModel):
    json_filename: str
    json_version: int
    markdown_filename: str
    markdown_version: int
    json_bytes: int
    markdown_bytes: int


class DossierSummary(StrictModel):
    topic: str
    topic_slug: str
    updated_at: datetime
    confidence: float
    json_version: int
