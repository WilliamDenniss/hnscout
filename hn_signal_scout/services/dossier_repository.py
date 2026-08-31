"""Application repository over versioned ADK artifact blobs."""

from __future__ import annotations

import json
import logging
from typing import Any, Protocol

from google.genai import types
from pydantic import ValidationError

from hn_signal_scout.models import Dossier, DossierSummary, LoadedDossier, SavedDossier
from hn_signal_scout.services.dossier_renderer import render_dossier_markdown

logger = logging.getLogger(__name__)

JSON_MIME_TYPE = "application/json"
MARKDOWN_MIME_TYPE = "text/markdown"
JSON_PREFIX = "user:hn-dossier-"


class ArtifactVersionLike(Protocol):
    version: int


class ArtifactContext(Protocol):
    async def save_artifact(
        self,
        filename: str,
        artifact: types.Part,
        custom_metadata: dict[str, Any] | None = None,
    ) -> int: ...

    async def load_artifact(
        self, filename: str, version: int | None = None
    ) -> types.Part | None: ...

    async def get_artifact_version(
        self, filename: str, version: int | None = None
    ) -> ArtifactVersionLike | None: ...

    async def list_artifacts(self) -> list[str]: ...


class DossierArtifactError(RuntimeError):
    """Artifact data is missing, invalid, unsupported, or unavailable."""


class PartialDossierSaveError(DossierArtifactError):
    """JSON was saved authoritatively, but its Markdown projection failed."""

    def __init__(self, message: str, *, json_version: int) -> None:
        super().__init__(message)
        self.json_version = json_version


def dossier_filenames(topic_slug: str) -> tuple[str, str]:
    stem = f"{JSON_PREFIX}{topic_slug}"
    return f"{stem}.json", f"{stem}.md"


class DossierRepository:
    """Serialize, validate, version, and observe canonical dossier artifacts."""

    async def load_latest(
        self, topic_slug: str, context: ArtifactContext
    ) -> LoadedDossier | None:
        json_filename, _ = dossier_filenames(topic_slug)
        metadata = await context.get_artifact_version(json_filename)
        if metadata is None:
            return None
        return await self._load(json_filename, metadata.version, context)

    async def load_version(
        self, topic_slug: str, version: int, context: ArtifactContext
    ) -> LoadedDossier | None:
        if version < 0:
            raise ValueError("artifact version must be nonnegative")
        json_filename, _ = dossier_filenames(topic_slug)
        metadata = await context.get_artifact_version(json_filename, version=version)
        if metadata is None:
            return None
        return await self._load(json_filename, metadata.version, context)

    async def _load(
        self, filename: str, version: int, context: ArtifactContext
    ) -> LoadedDossier | None:
        part = await context.load_artifact(filename, version=version)
        if part is None:
            return None
        if part.inline_data is None or part.inline_data.data is None:
            raise DossierArtifactError(
                f"artifact {filename} version {version} has no bytes"
            )
        if part.inline_data.mime_type != JSON_MIME_TYPE:
            raise DossierArtifactError(
                f"artifact {filename} version {version} has MIME type "
                f"{part.inline_data.mime_type!r}, expected {JSON_MIME_TYPE!r}"
            )
        try:
            raw = json.loads(part.inline_data.data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DossierArtifactError(
                f"artifact {filename} version {version} is not valid UTF-8 JSON"
            ) from exc
        schema_version = raw.get("schema_version") if isinstance(raw, dict) else None
        if schema_version != 1:
            raise DossierArtifactError(
                f"unsupported dossier schema version {schema_version!r}; expected 1"
            )
        try:
            dossier = Dossier.model_validate(raw)
        except ValidationError as exc:
            raise DossierArtifactError(
                f"artifact {filename} version {version} failed dossier "
                f"validation: {exc}"
            ) from exc
        logger.info(
            "dossier_artifact_loaded",
            extra={
                "artifact_filename": filename,
                "version": version,
                "bytes": len(part.inline_data.data),
                "schema_version": dossier.schema_version,
            },
        )
        return LoadedDossier(dossier=dossier, json_version=version, filename=filename)

    async def save(self, dossier: Dossier, context: ArtifactContext) -> SavedDossier:
        json_filename, markdown_filename = dossier_filenames(dossier.topic_slug)
        json_bytes = (
            json.dumps(
                dossier.model_dump(mode="json"),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n"
        ).encode("utf-8")
        json_part = types.Part.from_bytes(data=json_bytes, mime_type=JSON_MIME_TYPE)
        json_version = await context.save_artifact(
            json_filename,
            json_part,
            custom_metadata={
                "schema_version": dossier.schema_version,
                "topic_slug": dossier.topic_slug,
                "artifact_role": "canonical_dossier",
            },
        )
        markdown = render_dossier_markdown(dossier, json_version=json_version)
        markdown_bytes = markdown.encode("utf-8")
        markdown_part = types.Part.from_bytes(
            data=markdown_bytes, mime_type=MARKDOWN_MIME_TYPE
        )
        try:
            markdown_version = await context.save_artifact(
                markdown_filename,
                markdown_part,
                custom_metadata={
                    "schema_version": dossier.schema_version,
                    "topic_slug": dossier.topic_slug,
                    "artifact_role": "readable_projection",
                    "canonical_json_version": json_version,
                },
            )
        except Exception as exc:
            raise PartialDossierSaveError(
                f"canonical JSON saved as version {json_version}, but Markdown "
                "save failed",
                json_version=json_version,
            ) from exc

        logger.info(
            "dossier_artifacts_saved",
            extra={
                "json_filename": json_filename,
                "json_version": json_version,
                "json_bytes": len(json_bytes),
                "markdown_filename": markdown_filename,
                "markdown_version": markdown_version,
                "markdown_bytes": len(markdown_bytes),
                "schema_version": dossier.schema_version,
            },
        )
        return SavedDossier(
            json_filename=json_filename,
            json_version=json_version,
            markdown_filename=markdown_filename,
            markdown_version=markdown_version,
            json_bytes=len(json_bytes),
            markdown_bytes=len(markdown_bytes),
        )

    async def list_available(self, context: ArtifactContext) -> list[DossierSummary]:
        filenames = await context.list_artifacts()
        summaries: list[DossierSummary] = []
        for filename in sorted(filenames):
            if not filename.startswith(JSON_PREFIX) or not filename.endswith(".json"):
                continue
            slug = filename[len(JSON_PREFIX) : -len(".json")]
            try:
                loaded = await self.load_latest(slug, context)
            except DossierArtifactError:
                logger.warning(
                    "invalid_dossier_omitted_from_listing",
                    extra={"artifact_filename": filename},
                )
                continue
            if loaded is None:
                continue
            summaries.append(
                DossierSummary(
                    topic=loaded.dossier.topic,
                    topic_slug=loaded.dossier.topic_slug,
                    updated_at=loaded.dossier.updated_at,
                    confidence=loaded.dossier.thesis.confidence,
                    json_version=loaded.json_version,
                )
            )
        return sorted(
            summaries, key=lambda value: (value.topic_slug, value.json_version)
        )
