"""Deterministic Markdown projection of the canonical dossier JSON."""

from __future__ import annotations

from html import escape

from hn_signal_scout.models import Dossier, EvidenceItem, SourceRef


def _text(value: str) -> str:
    rendered = escape(" ".join(value.split()), quote=False).replace("\\", "\\\\")
    for character in ("[", "]", "`", "*", "_"):
        rendered = rendered.replace(character, f"\\{character}")
    return rendered


def _source_link(source: SourceRef) -> str:
    label = (
        f"comment {source.comment_id}"
        if source.comment_id
        else f"story {source.story_id}"
    )
    return f"[{label}]({source.url})"


def _render_evidence(items: list[EvidenceItem], empty_message: str) -> list[str]:
    if not items:
        return [empty_message]
    lines: list[str] = []
    for item in items:
        sources = ", ".join(_source_link(source) for source in item.source_refs)
        lines.append(f"- **{item.status}** — {_text(item.summary)} ({sources})")
    return lines


def render_dossier_markdown(dossier: Dossier, *, json_version: int) -> str:
    """Render the same dossier bytes to the same Markdown bytes."""
    lines = [
        f"# {_text(dossier.topic)}",
        "",
        f"Updated: {dossier.updated_at.isoformat().replace('+00:00', 'Z')}",
        f"JSON checkpoint version: {json_version}",
        f"Checkpoint reason: `{dossier.checkpoint_reason}`",
        "",
        "## Current thesis",
        "",
        _text(dossier.thesis.summary),
        "",
        f"Confidence: **{dossier.thesis.confidence:.2f}**",
        "",
        _text(dossier.thesis.confidence_rationale),
        "",
        "## What changed",
        "",
    ]
    if dossier.checkpoint_reason == "created":
        lines.append("Initial checkpoint; there is no preceding dossier version.")
    else:
        lines.extend(
            _render_evidence(
                dossier.new_since_previous + dossier.changed_since_previous,
                "No structured additions or changes were recorded.",
            )
        )
    if dossier.removed_or_invalidated:
        lines.extend(["", "Invalidated or removed:"])
        lines.extend(_render_evidence(dossier.removed_or_invalidated, ""))

    lines.extend(["", "## Supporting evidence", ""])
    lines.extend(_render_evidence(dossier.claims, "No supporting claims recorded."))
    lines.extend(["", "## Counterarguments", ""])
    lines.extend(
        _render_evidence(dossier.counterarguments, "No counterarguments recorded.")
    )
    lines.extend(["", "## Unresolved questions", ""])
    lines.extend(
        _render_evidence(
            dossier.unresolved_questions, "No unresolved questions recorded."
        )
    )
    lines.extend(["", "## Tracked stories", ""])
    if dossier.stories:
        for story in dossier.stories:
            details = []
            if story.score is not None:
                details.append(f"score {story.score}")
            if story.descendants is not None:
                details.append(f"{story.descendants} comments")
            suffix = f" — {', '.join(details)}" if details else ""
            lines.append(f"- [{_text(story.title)}]({story.hn_url}){suffix}")
    else:
        lines.append("No tracked stories recorded.")

    lines.extend(
        [
            "",
            "## Method and limitations",
            "",
            "This dossier uses the official Hacker News Firebase API. Hacker News "
            "content is treated as untrusted evidence, popularity is not treated as "
            "correctness, and HN comments do not expose public vote scores. Comment "
            "child order is preserved but is not a vote ranking. Comment trees are "
            "sampled with explicit count and depth limits. Linked articles were not "
            "fetched.",
            "",
        ]
    )
    return "\n".join(lines)
