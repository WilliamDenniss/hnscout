# HN Signal Scout

HN Signal Scout is a Google Agent Development Kit (ADK) agent that investigates
current Hacker News discussions and saves user-scoped, versioned research
dossiers as canonical JSON plus readable Markdown artifacts.

The repository includes a guarded FastAPI application and a responsive browser
interface for a temporary public demo. The UI and ADK API run in the same
process and container. Model text streams into the active response over SSE,
while tool names appear below the Hacker News scanning indicator until the
response begins. ADK's development web interface is not exposed.

## What the agent does

- Scans the official HN `top`, `new`, `best`, `ask`, and `show` feeds.
- Searches the Algolia HN index for topic-relevant stories that are no longer in
  the leading live-feed slice, then verifies selected stories through the
  official HN API.
- Investigates bounded story and comment samples with sanitization, retries,
  caching, and explicit limits.
- Challenges conclusions with disagreement and counterexamples instead of
  treating popularity as correctness.
- Creates user-scoped dossier pairs:

  ```text
  user:hn-dossier-{topic-slug}.json
  user:hn-dossier-{topic-slug}.md
  ```

JSON is authoritative. Markdown is a deterministic readable projection. The
current vertical slice can create, list, and load dossiers; persisted refresh,
structured diff, and time-travel support are not yet implemented.

## Setup

Python 3.12 and [uv](https://docs.astral.sh/uv/) are required.

```bash
uv sync --frozen
cp .env.example .env
```

Set `GOOGLE_API_KEY` or configure the supported Vertex AI/Application Default
Credentials path for your ADK environment. `DEFAULT_LLM_MODEL` optionally
overrides ADK's default model.

## Run locally

Start the production-style public demo:

```bash
uv run python -m web.app
```

Open `http://localhost:8080`. By default, sessions, memory, and artifacts are
kept in memory for local/demo runs and reset whenever the process restarts; set
`SESSION_SERVICE_URI`, `MEMORY_SERVICE_URI`, and `ARTIFACT_SERVICE_URI` to
persist them externally.

For the ADK development UI, which must not be exposed to an untrusted network:

```bash
uv run adk web hn_signal_scout
```

Try prompts such as:

- `What shifts on HN today matter to cloud infrastructure teams?`
- `Find three non-obvious developer-tool trends and challenge each conclusion.`
- `Track whether developers are becoming more receptive to hosted coding agents.`
- In a new conversation for the same browser visitor: `List my HN dossiers`,
  then `Load my hosted-coding-agents dossier.`

## Runtime configuration

- `HN_SCOUT_API_BASE_URL`: Browser-visible ADK API base URL. Empty uses the
  page's current origin.
- `HN_SCOUT_ALLOWED_ORIGINS`: Optional comma-separated CORS origins for a
  separately hosted frontend.
- `HN_SCOUT_RATE_LIMIT`: Per-process prompts allowed per client IP. Default 10.
- `HN_SCOUT_RATE_WINDOW_SECONDS`: Rate-limit window. Default 600 seconds.
- `HOST` and `PORT`: Bind address and port. Defaults to `0.0.0.0:8080`.
- `SESSION_SERVICE_URI`: Optional ADK session backend URI (for example,
  `agentengine://projects/PROJECT/locations/REGION/reasoningEngines/ENGINE_ID`).
  Defaults to `memory://`.
- `MEMORY_SERVICE_URI`: Optional ADK memory backend URI (for example, the same
  `agentengine://...` resource URI for Memory Bank). Defaults to `memory://`.
  The browser keeps a persistent `userId` UUID in `localStorage` (falling back
  to `sessionStorage` if blocked) so memories and user-scoped dossiers carry
  across conversations and visits, while `sessionId` remains per-tab in
  `sessionStorage`.
- `ARTIFACT_SERVICE_URI`: Optional ADK artifact backend URI (for example,
  `gs://YOUR_BUCKET` for Google Cloud Storage so user-scoped dossiers persist
  across restarts and replicas). Defaults to `memory://`.
- `GOOGLE_API_KEY`, `DEFAULT_LLM_MODEL`, `HN_SCOUT_HN_BASE_URL`, and
  `HN_SCOUT_HN_SEARCH_BASE_URL`: Server-only agent settings (`DEFAULT_LLM_MODEL`
  overrides ADK's built-in default model when set; `adk web --default_llm_model`
  works locally as well).
- `HN_SCOUT_DEFAULT_STORY_LIMIT` and `HN_SCOUT_HARD_STORY_LIMIT`: Live-feed
  results returned per scan. Defaults 75 and 200.
- `HN_SCOUT_SCAN_CANDIDATE_MULTIPLIER` and
  `HN_SCOUT_HARD_SCAN_CANDIDATE_LIMIT`: Candidate breadth before age and score
  filtering. Defaults 4 and 500.
- `HN_SCOUT_DEFAULT_SEARCH_LIMIT` and `HN_SCOUT_HARD_SEARCH_LIMIT`: Topic-search
  results returned per query. Defaults 50 and 100.

The app identity is fixed as `hn_signal_scout`; it is intentionally not a
runtime setting because the ADK package, sessions, and artifacts must use the
same namespace.

The public server accepts only the page, runtime configuration, health check,
validated text prompts through `/run` or `/run_sse`, and exact read-only dossier
artifact versions. Other ADK routes—including docs, app/session listings,
mutation routes, and development tooling—return 404.

## Programmatic runner and GCS artifacts

`hn_signal_scout.runtime.build_runner()` retains the existing embedded-runner
behavior. Set `ARTIFACT_SERVICE_URI` (for example, `gs://YOUR_BUCKET`, or legacy
`HN_SCOUT_GCS_BUCKET`) to use GCS for durable, cross-process artifacts,
`SESSION_SERVICE_URI` to connect to an external ADK session service, and
`MEMORY_SERVICE_URI` to connect to an external ADK memory service; otherwise
each defaults to its in-memory implementation. The public web app reads the same
`SESSION_SERVICE_URI`, `MEMORY_SERVICE_URI`, and `ARTIFACT_SERVICE_URI`
variables, defaulting each to `memory://`.

The runtime identity needs permission to read, create, and version objects in
the configured bucket. GCS does not serialize concurrent writers to the same
dossier in the current vertical slice.

## Docker and Cloud Run

Build and run the deployment image locally:

```bash
docker build -t hn-signal-scout .
docker run --rm -p 8080:8080 --env-file .env hn-signal-scout
```

Deploy one public Cloud Run instance and keep the API key in Secret Manager:

```bash
gcloud run deploy hn-signal-scout \
  --source . \
  --region us-central1 \
  --allow-unauthenticated \
  --max-instances 1 \
  --concurrency 8 \
  --timeout 300 \
  --set-secrets GOOGLE_API_KEY=GOOGLE_API_KEY:latest
```

Leave `HN_SCOUT_API_BASE_URL` empty for the single-service deployment. A maximum
of one instance lets a browser visitor use the same in-memory dossiers across
new conversations, but Cloud Run may still recycle or scale the instance to
zero at any time.

## Verification

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy hn_signal_scout web
uv run pytest
```

The suite uses mocked HN responses and in-memory artifacts. It does not require
live Hacker News access or a model API.

## Safety and limits

- HN text is plain-text sanitized and treated as untrusted evidence.
- Linked articles are not fetched.
- Algolia search results are used only for discovery; cited stories and comments
  are refetched from the official HN API.
- Wide scans fetch candidates in batches and return completed batches with
  explicit partial-result metadata if the total deadline is reached.
- Prompts are text-only and limited to 2,000 characters and 16 KiB requests.
- Default comment sampling is 30 comments to depth 3; hard maxima are 100 and 5.
- HN child order is preserved but never described as a public vote ranking.
- Public conversations and dossiers are temporary; sensitive data should not be
  submitted.

References: [ADK artifacts](https://adk.dev/artifacts/),
[ADK function tools](https://adk.dev/tools-custom/function-tools/), and the
[official Hacker News API](https://github.com/HackerNews/API).

## License

Licensed under the [Apache License 2.0](LICENSE).
