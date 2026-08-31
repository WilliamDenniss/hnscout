"""Stable, filename-safe topic slugs."""

from __future__ import annotations

import re
import unicodedata

_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def topic_slug(topic: str, *, max_length: int = 64) -> str:
    """Normalize a topic to lowercase ASCII words separated by hyphens."""
    normalized = unicodedata.normalize("NFKD", topic).encode("ascii", "ignore").decode()
    slug = _NON_ALNUM.sub("-", normalized.lower()).strip("-")
    slug = slug[:max_length].rstrip("-")
    if not slug:
        raise ValueError("topic must contain at least one letter or number")
    return slug
