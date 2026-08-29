# HN Signal Scout

HN Signal Scout is a Google Agent Development Kit (ADK) agent that investigates
current Hacker News discussions and saves user-scoped, versioned research dossiers
as canonical JSON plus readable Markdown artifacts.

This repository implements the first vertical slice from the handoff:

- Phase 2: read-only scans of the official HN `top`, `new`, `best`, `ask`, and
  `show` feeds; bounded story/comment investigation; update hints; sanitization,
  timeouts, retries, caching, and model-result limits.
- Phase 3: typed dossier creation, deterministic rendering, user-scoped ADK
  artifact persistence, cross-session loading/listing, session pointer metadata,
  and cross-user isolation tests.

Refresh policy enforcement, structured diffs, and time travel are intentionally
left for Phase 4. The root agent says so instead of pretending those operations
are already available.

## Architecture

```text
ADK root Agent
  -> high-level HN tools
       -> HNClient
            -> official Firebase HN API
  -> dossier tools
       -> DossierRepository
            -> ADK ArtifactService
       -> deterministic Markdown renderer
```

HN network calls live only in `app/services/hn_client.py`. Artifact blob handling
lives only in `app/services/dossier_repository.py`. The model receives normalized,
bounded dictionaries and never manipulates `google.genai.types.Part` directly.

Artifacts use ADK's user namespace so the same user can retrieve them from a new
session:

```text
user:hn-dossier-{topic-slug}.json
user:hn-dossier-{topic-slug}.md
```

JSON is authoritative. Markdown is a projection and its version is tracked
separately.

## Setup

Python 3.11 or newer is required.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
cp .env.example .env
```

Set `GOOGLE_API_KEY` or configure the supported Vertex AI/Application Default
Credentials path for your ADK environment. Change `HN_SCOUT_MODEL` if needed.

## Run locally

For an ephemeral smoke test:

```bash
.venv/bin/adk web \
  --artifact_service_uri=memory:// \
  --session_service_uri=memory:// \
  app
```

For a local demo whose artifacts survive restarts, omit the explicit service
flags and let ADK use its local `.adk` storage, or select a file artifact service:

```bash
.venv/bin/adk web \
  --artifact_service_uri="file://$PWD/.adk/artifacts" \
  --session_service_uri="sqlite:///$PWD/.adk/sessions.db" \
  app
```

Do not expose the development web server to an untrusted network.

Try prompts such as:

- `What shifts on HN today matter to cloud infrastructure teams?`
- `Find three non-obvious developer-tool trends and challenge each conclusion.`
- `Track whether developers are becoming more receptive to hosted coding agents.`
- In another session for the same user: `List my HN dossiers`, then
  `Load my hosted-coding-agents dossier.`

## Persistent GCS artifacts

ADK accepts a GCS artifact service directly:

```bash
.venv/bin/adk web \
  --artifact_service_uri=gs://YOUR_BUCKET \
  --session_service_uri="sqlite:///$PWD/.adk/sessions.db" \
  app
```

For an embedded runner, set `HN_SCOUT_GCS_BUCKET` and call
`app.runtime.build_runner()`. Without that environment variable, the helper uses
`InMemoryArtifactService`, which is appropriate only for tests and short local
smoke runs.

The runtime identity needs permission to read, create, and version objects in the
bucket. Configure Application Default Credentials and bucket IAM before starting
the runner. GCS makes dossiers durable across process restarts and replicas, but
the current slice does not yet serialize concurrent writers to the same dossier.

## Verification

```bash
.venv/bin/ruff format --check .
.venv/bin/ruff check .
.venv/bin/mypy app
.venv/bin/python -m pytest
```

Tests use mocked HN responses and ADK's `InMemoryArtifactService`; the default
suite never depends on live Hacker News or a model API. Coverage includes retries,
per-call caching, deleted/null items, breadth/depth limits, HTML sanitization,
artifact MIME types and versions, deterministic bytes, partial-save reporting,
cross-session retrieval, and user isolation.

## Safety and limits

- HN text is plain-text sanitized and explicitly marked untrusted.
- Default comment sampling is 30 comments to depth 3; hard maxima are 100 and 5.
- Comment text is capped at 800 characters.
- Feed scans return at most 100 stories.
- HN child order is preserved but never described as public vote ranking.
- Linked articles are not fetched.
- A failed artifact operation is surfaced; the agent must never claim a save that
  did not occur.

References: [ADK artifacts](https://adk.dev/artifacts/),
[ADK function tools](https://adk.dev/tools-custom/function-tools/), and the
[official Hacker News API](https://github.com/HackerNews/API).

