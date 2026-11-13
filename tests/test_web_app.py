from __future__ import annotations

import asyncio
import base64
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from hn_signal_scout.config import Settings
from web import app as web_app


def _run_payload(
    *,
    text: str = "Find current infrastructure signals",
    streaming: bool = False,
) -> dict[str, Any]:
    return {
        "appName": "hn_signal_scout",
        "userId": str(uuid4()),
        "sessionId": str(uuid4()),
        "newMessage": {"role": "user", "parts": [{"text": text}]},
        "streaming": streaming,
    }


def _inline_data(text: str, mime_type: str) -> dict[str, dict[str, str]]:
    encoded = base64.b64encode(text.encode()).decode()
    return {"inlineData": {"mimeType": mime_type, "data": encoded}}


@pytest.fixture
def app_factory(monkeypatch) -> Callable[..., FastAPI]:
    def build(
        *,
        fail_run: bool = False,
        run_gate: tuple[asyncio.Event, asyncio.Event] | None = None,
        stream_error: bool = False,
        stream_gate: tuple[asyncio.Event, asyncio.Event] | None = None,
        **environment: str,
    ) -> FastAPI:
        for name in (
            "HN_SCOUT_API_BASE_URL",
            "HN_SCOUT_ALLOWED_ORIGINS",
            "HN_SCOUT_RATE_LIMIT",
            "HN_SCOUT_RATE_WINDOW_SECONDS",
            "SESSION_SERVICE_URI",
            "MEMORY_SERVICE_URI",
            "ARTIFACT_SERVICE_URI",
            "DEFAULT_LLM_MODEL",
        ):
            monkeypatch.delenv(name, raising=False)
        for name, value in environment.items():
            monkeypatch.setenv(name, value)

        expected_session_uri = (
            environment.get("SESSION_SERVICE_URI", "").strip() or "memory://"
        )
        expected_memory_uri = (
            environment.get("MEMORY_SERVICE_URI", "").strip() or "memory://"
        )
        raw_artifact_uri = environment.get("ARTIFACT_SERVICE_URI", "").strip()
        expected_artifact_uri = (
            raw_artifact_uri.rstrip("/")
            if raw_artifact_uri.startswith("gs://")
            else (raw_artifact_uri or "memory://")
        )
        expected_default_model = (
            environment.get("DEFAULT_LLM_MODEL", "").strip() or None
        )

        def fake_adk_app(**options: Any) -> FastAPI:
            assert options["agents_dir"].endswith("/hn_signal_scout")
            assert options["web"] is False
            assert options["auto_create_session"] is True
            assert options["session_service_uri"] == expected_session_uri
            assert options["memory_service_uri"] == expected_memory_uri
            assert options["artifact_service_uri"] == expected_artifact_uri
            assert options["default_llm_model"] == expected_default_model
            app = FastAPI()

            @app.get("/health")
            async def health() -> dict[str, str]:
                return {"status": "ok"}

            @app.post("/run")
            async def run(request: Request) -> list[dict[str, Any]]:
                if fail_run:
                    raise RuntimeError("private test failure")
                payload = await request.json()
                if run_gate is not None:
                    started, release = run_gate
                    started.set()
                    await release.wait()
                return [
                    {
                        "author": "hn_signal_scout",
                        "content": {
                            "role": "model",
                            "parts": [
                                {"text": payload["newMessage"]["parts"][0]["text"]}
                            ],
                        },
                        "actions": {
                            "artifactDelta": {
                                "user:hn-dossier-hosted-agents.json": 2,
                                "user:hn-dossier-hosted-agents.md": 1,
                            }
                        },
                    }
                ]

            @app.post("/run_sse")
            async def run_sse(request: Request) -> StreamingResponse:
                if fail_run:
                    raise RuntimeError("private test failure")
                payload = await request.json()

                async def event_stream():
                    if stream_gate is not None:
                        started, release = stream_gate
                        started.set()
                        await release.wait()
                    if stream_error:
                        yield (
                            'data: {"error":"private stream failure",'
                            '"error_details":{"stacktrace":"secret traceback"}}\n\n'
                        )
                        return
                    text = payload["newMessage"]["parts"][0]["text"]
                    tool_event = {
                        "author": "hn_signal_scout",
                        "content": {
                            "role": "model",
                            "parts": [
                                {"functionCall": {"name": "scan_hn_feed", "args": {}}}
                            ],
                        },
                        "actions": {"artifactDelta": {}},
                    }
                    partial_event = {
                        "author": "hn_signal_scout",
                        "partial": True,
                        "content": {
                            "role": "model",
                            "parts": [{"text": text[:8]}],
                        },
                        "actions": {"artifactDelta": {}},
                    }
                    final_event = {
                        "author": "hn_signal_scout",
                        "partial": False,
                        "content": {
                            "role": "model",
                            "parts": [{"text": text}],
                        },
                        "actions": {
                            "artifactDelta": {
                                "user:hn-dossier-hosted-agents.json": 2,
                                "user:hn-dossier-hosted-agents.md": 1,
                            }
                        },
                    }
                    for event in (tool_event, partial_event, final_event):
                        yield f"data: {json.dumps(event)}\n\n"

                return StreamingResponse(
                    event_stream(),
                    media_type="text/event-stream",
                )

            @app.get(
                "/apps/{app_name}/users/{user_id}/sessions/{session_id}/"
                "artifacts/{artifact_name:path}/versions/{version_id}"
            )
            async def artifact(artifact_name: str) -> dict[str, Any]:
                if artifact_name.endswith(".md"):
                    return _inline_data(
                        "# Hosted agents\n\nEvidence with [source](https://news.ycombinator.com/item?id=1).",
                        "text/markdown",
                    )
                return _inline_data(
                    '{"schema_version":1,"topic":"Hosted agents"}',
                    "application/json",
                )

            @app.get("/list-apps")
            async def list_apps() -> list[str]:
                return ["should-not-be-public"]

            return app

        monkeypatch.setattr(web_app, "get_fast_api_app", fake_adk_app)
        return web_app.create_app()

    return build


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.8", 1234)),
        base_url="http://testserver",
    )


async def test_serves_chat_ui_runtime_config_and_health(app_factory) -> None:
    app = app_factory(HN_SCOUT_API_BASE_URL="https://api.example.test/adk/")
    async with _client(app) as client:
        page = await client.get("/")
        favicon = await client.get("/favicon.svg")
        config = await client.get("/runtime-config.json")
        health = await client.get("/health")

    assert page.status_code == 200
    assert "HN Signal Scout" in page.text
    assert "Find the signal in the noise" in page.text
    assert '<link rel="icon" href="/favicon.svg" type="image/svg+xml">' in page.text
    assert '<img class="mark" src="/favicon.svg" alt=""' in page.text
    assert page.text.count('class="prompt-chip"') == 6
    assert page.headers["cache-control"] == "no-store"
    assert page.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert "https://api.example.test" in page.headers["content-security-policy"]
    assert 'apiUrl("/run_sse")' in page.text
    assert '"Accept": "text/event-stream"' in page.text
    assert "response.body.getReader()" in page.text
    assert "streaming: true" in page.text
    assert "event.partial === true" in page.text
    assert "part.functionCall?.name" in page.text
    assert "functionCall?.args" not in page.text
    assert 'tools.className = "thinking-tools"' in page.text
    assert 'block.className = "thinking-tool"' in page.text
    assert "block.textContent = name" in page.text
    assert "thinking.isConnected" in page.text
    assert 'document.createElement("details")' not in page.text
    assert favicon.status_code == 200
    assert favicon.headers["content-type"].startswith("image/svg+xml")
    assert '<svg xmlns="http://www.w3.org/2000/svg"' in favicon.text
    assert config.json() == {
        "apiBaseUrl": "https://api.example.test/adk",
        "appName": "hn_signal_scout",
        "rootAgentName": "hn_signal_scout",
        "maxPromptCharacters": 2000,
        "temporarySessions": True,
    }
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}


def test_prompt_bank_has_balanced_unique_examples() -> None:
    source = Path(web_app.INDEX_PATH).read_text(encoding="utf-8")
    match = re.search(
        r'<script id="prompt-bank" type="application/json">(.*?)</script>',
        source,
        re.DOTALL,
    )

    assert match is not None
    bank = json.loads(match.group(1))
    assert len(bank) == 30
    assert len({entry["id"] for entry in bank}) == 30
    assert len({entry["text"] for entry in bank}) == 30
    assert all(entry["text"].strip() == entry["text"] for entry in bank)
    assert all(
        0 < len(entry["text"]) <= web_app.MAX_PROMPT_CHARACTERS for entry in bank
    )

    group_counts: dict[str, int] = {}
    for entry in bank:
        group_counts[entry["group"]] = group_counts.get(entry["group"], 0) + 1
    assert group_counts == {
        "continuity": 5,
        "counterevidence": 5,
        "cross-feed": 5,
        "deep-discussion": 5,
        "early-signal": 5,
        "save-dossier": 5,
    }

    assert "function selectPromptExamples(bank, random = Math.random)" in source
    assert "entries[Math.floor(random() * entries.length)]" in source
    assert "renderPromptExamples();" in source
    assert "button.dataset.promptId = example.id" in source
    assert "button.dataset.promptGroup = example.group" in source


async def test_valid_run_body_reaches_adk_with_body_intact(app_factory) -> None:
    app = app_factory()
    payload = _run_payload(text="Challenge today's infrastructure consensus")
    async with _client(app) as client:
        response = await client.post("/run", json=payload)

    assert response.status_code == 200
    event = response.json()[0]
    assert (
        event["content"]["parts"][0]["text"]
        == payload["newMessage"]["parts"][0]["text"]
    )
    assert event["actions"]["artifactDelta"] == {
        "user:hn-dossier-hosted-agents.json": 2,
        "user:hn-dossier-hosted-agents.md": 1,
    }
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_streamed_run_reaches_adk_and_returns_sse(app_factory) -> None:
    app = app_factory()
    payload = _run_payload(
        text="Challenge today's infrastructure consensus",
        streaming=True,
    )
    async with _client(app) as client:
        response = await client.post("/run_sse", json=payload)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-accel-buffering"] == "no"
    frames = [
        json.loads(line.removeprefix("data: "))
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    assert frames[0]["content"]["parts"][0]["functionCall"]["name"] == ("scan_hn_feed")
    assert frames[1]["partial"] is True
    assert frames[2]["partial"] is False
    assert (
        frames[2]["content"]["parts"][0]["text"]
        == payload["newMessage"]["parts"][0]["text"]
    )
    assert frames[2]["actions"]["artifactDelta"] == {
        "user:hn-dossier-hosted-agents.json": 2,
        "user:hn-dossier-hosted-agents.md": 1,
    }


async def test_streamed_run_sanitizes_adk_errors(app_factory) -> None:
    app = app_factory(stream_error=True)
    async with _client(app) as client:
        response = await client.post(
            "/run_sse",
            json=_run_payload(streaming=True),
        )

    assert response.status_code == 200
    assert "private stream failure" not in response.text
    assert "secret traceback" not in response.text
    event = json.loads(response.text.removeprefix("data: "))
    assert event["error"].startswith("The server could not complete this request.")
    assert "Error reference:" in event["error"]


async def test_session_stays_locked_until_stream_finishes(app_factory) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    app = app_factory(stream_gate=(started, release))
    payload = _run_payload(streaming=True)

    async with _client(app) as client:
        first_request = asyncio.create_task(client.post("/run_sse", json=payload))
        await asyncio.wait_for(started.wait(), timeout=1)
        second = await client.post("/run_sse", json=payload)
        release.set()
        first = await asyncio.wait_for(first_request, timeout=1)

    assert first.status_code == 200
    assert second.status_code == 409


async def test_unhandled_run_error_returns_safe_json_500(app_factory) -> None:
    app = app_factory(fail_run=True)
    async with _client(app) as client:
        response = await client.post("/run", json=_run_payload())

    assert response.status_code == 500
    detail = response.json()["detail"]
    assert detail.startswith("The server could not complete this request.")
    assert "Error reference:" in detail
    assert "private test failure" not in detail
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    "change, expected",
    [
        ({"appName": "app"}, "appName"),
        ({"userId": "not-a-uuid"}, "UUID"),
        ({"sessionId": str(uuid4()).upper()}, "UUID"),
        ({"streaming": True}, "/run_sse"),
        ({"streaming": "yes"}, "boolean"),
        ({"newMessage": {"role": "user", "parts": [{"text": ""}]}}, "empty"),
        (
            {
                "newMessage": {
                    "role": "user",
                    "parts": [{"inlineData": {"data": "unsafe"}}],
                }
            },
            "Only text",
        ),
        ({"unknown": True}, "unsupported fields"),
    ],
)
async def test_rejects_unsupported_public_run_payloads(
    app_factory,
    change: dict[str, Any],
    expected: str,
) -> None:
    app = app_factory()
    payload = _run_payload()
    payload.update(change)
    async with _client(app) as client:
        response = await client.post("/run", json=payload)

    assert response.status_code == 400
    assert expected in response.json()["detail"]


async def test_stream_endpoint_requires_streaming_true(app_factory) -> None:
    app = app_factory()
    async with _client(app) as client:
        response = await client.post("/run_sse", json=_run_payload())

    assert response.status_code == 400
    assert "streaming must be true" in response.json()["detail"]


async def test_rejects_content_type_prompt_and_body_limits(app_factory) -> None:
    app = app_factory()
    async with _client(app) as client:
        wrong_type = await client.post("/run", content=b"{}")
        long_prompt = await client.post("/run", json=_run_payload(text="x" * 2_001))
        large_body = await client.post(
            "/run",
            content=b"{" + b"x" * web_app.MAX_REQUEST_BYTES + b"}",
            headers={"Content-Type": "application/json"},
        )

    assert wrong_type.status_code == 415
    assert long_prompt.status_code == 400
    assert "2,000" in long_prompt.json()["detail"]
    assert large_body.status_code == 400
    assert "too large" in large_body.json()["detail"]


async def test_rate_limits_valid_prompts_by_client(app_factory) -> None:
    app = app_factory(
        HN_SCOUT_RATE_LIMIT="1",
        HN_SCOUT_RATE_WINDOW_SECONDS="60",
    )
    async with _client(app) as client:
        first = await client.post("/run", json=_run_payload())
        second = await client.post("/run", json=_run_payload())

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.headers["retry-after"] == "60"


async def test_rejects_concurrent_turn_for_same_visitor_session(app_factory) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    app = app_factory(run_gate=(started, release))
    payload = _run_payload()

    async with _client(app) as client:
        first_task = asyncio.create_task(client.post("/run", json=payload))
        await asyncio.wait_for(started.wait(), timeout=1)
        second = await client.post("/run", json=payload)
        release.set()
        first = await first_task

    assert first.status_code == 200
    assert second.status_code == 409
    assert "already processing" in second.json()["detail"]


async def test_allows_only_exact_versioned_dossier_artifacts(app_factory) -> None:
    app = app_factory()
    user_id = str(uuid4())
    session_id = str(uuid4())
    stem = f"/apps/hn_signal_scout/users/{user_id}/sessions/{session_id}/artifacts/"
    markdown_path = stem + "user%3Ahn-dossier-hosted-agents.md/versions/1"
    json_path = stem + "user%3Ahn-dossier-hosted-agents.json/versions/2"
    async with _client(app) as client:
        markdown = await client.get(markdown_path)
        canonical = await client.get(json_path)
        latest = await client.get(
            stem + "user%3Ahn-dossier-hosted-agents.md/versions/latest"
        )
        unrelated = await client.get(stem + "notes.txt/versions/0")
        listing = await client.get(stem.rstrip("/"))
        apps = await client.get("/list-apps")
        docs = await client.get("/docs")
        stream = await client.post("/run_sse", json={})
        other_stream = await client.post("/run_live", json={})

    assert markdown.status_code == 200
    assert markdown.json()["inlineData"]["mimeType"] == "text/markdown"
    assert canonical.status_code == 200
    assert canonical.json()["inlineData"]["mimeType"] == "application/json"
    assert latest.status_code == 404
    assert unrelated.status_code == 404
    assert listing.status_code == 404
    assert apps.status_code == 404
    assert docs.status_code == 404
    assert stream.status_code == 400
    assert other_stream.status_code == 404


def test_fixed_app_name_ignores_removed_environment_override(monkeypatch) -> None:
    monkeypatch.setenv("HN_SCOUT_APP_NAME", "other")
    assert Settings.from_env().app_name == "hn_signal_scout"


@pytest.mark.parametrize(
    "name, value",
    [
        ("HN_SCOUT_API_BASE_URL", "javascript:alert(1)"),
        ("HN_SCOUT_API_BASE_URL", "https://user:secret@example.test"),
        ("HN_SCOUT_ALLOWED_ORIGINS", "not-a-url"),
    ],
)
def test_rejects_invalid_web_url_environment(
    monkeypatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match="absolute HTTP"):
        web_app.create_app()


@pytest.mark.parametrize(
    "name, value",
    [
        ("HN_SCOUT_RATE_LIMIT", "zero"),
        ("HN_SCOUT_RATE_LIMIT", "0"),
        ("HN_SCOUT_RATE_WINDOW_SECONDS", "86401"),
    ],
)
def test_rejects_invalid_integer_environment(
    monkeypatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match=name):
        web_app.create_app()


def test_client_ip_uses_cloud_run_forwarding_position() -> None:
    request = Request(
        {
            "type": "http",
            "headers": [
                (
                    b"x-forwarded-for",
                    b"spoofed.example, 203.0.113.9, 35.191.0.1",
                )
            ],
            "client": ("127.0.0.1", 1234),
        }
    )

    assert web_app._client_ip(request) == "203.0.113.9"


def test_main_uses_host_and_port_environment(monkeypatch) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setenv("HOST", "127.0.0.2")
    monkeypatch.setenv("PORT", "9876")
    monkeypatch.setattr(
        web_app.uvicorn,
        "run",
        lambda application, **kwargs: calls.append(
            {"application": application, **kwargs}
        ),
    )

    web_app.main()

    assert calls == [
        {
            "application": web_app.app,
            "host": "127.0.0.2",
            "port": 9876,
            "proxy_headers": True,
        }
    ]


def test_client_contract_is_safe_and_dossier_aware() -> None:
    source = Path(web_app.INDEX_PATH).read_text(encoding="utf-8")

    assert ".innerHTML" not in source
    assert "document.createTextNode" in source
    assert '["http:", "https:"]' in source
    assert "function trimBareLink(source)" in source
    assert "bare: true" in source
    assert "link.textContent = targetText" in source
    assert 'rel = "noopener noreferrer"' in source
    assert "part.thought" in source
    assert "event.author !== config.rootAgentName" in source
    assert "event.actions?.artifactDelta" in source
    assert "user:hn-dossier-" in source
    assert "Promise.allSettled" in source
    assert 'fetchArtifact(userId, sessionId, group.md, "text/markdown")' in source
    assert 'fetchArtifact(userId, sessionId, group.json, "application/json")' in source
    assert 'new TextDecoder("utf-8", { fatal: true })' in source
    assert 'replace(/-/g, "+").replace(/_/g, "/")' in source
    assert "`${userId}:${artifact.name}:${artifact.version}`" in source
    assert "Open full report" in source
    assert "Download Markdown" in source
    assert "Download JSON" in source
    assert "Readable report unavailable" in source
    assert "localStorage.getItem(userKey);" in source
    assert "const userId = storedUuid(userStorage(), userKey);" in source
    assert "const sessionId = storedUuid(sessionStorage, sessionKey);" in source

    reset_handler = source.split('newConversation.addEventListener("click"', 1)[1]
    reset_handler = reset_handler.split("});", 1)[0]
    assert "sessionKey" in reset_handler
    assert "userKey" not in reset_handler


async def test_session_service_uri_configures_adk_and_runtime_config(
    app_factory,
) -> None:
    uri = (
        "agentengine://projects/test-project/locations/us-central1/"
        "reasoningEngines/12345"
    )
    app = app_factory(SESSION_SERVICE_URI=uri)
    async with _client(app) as client:
        config = await client.get("/runtime-config.json")

    assert config.status_code == 200
    assert config.json()["temporarySessions"] is False
    assert "SESSION_SERVICE_URI" in web_app._PUBLIC_SERVER_ENV_KEYS


async def test_memory_service_uri_configures_adk(app_factory) -> None:
    uri = (
        "agentengine://projects/test-project/locations/us-central1/"
        "reasoningEngines/12345"
    )
    app = app_factory(MEMORY_SERVICE_URI=uri)
    async with _client(app) as client:
        config = await client.get("/runtime-config.json")

    assert config.status_code == 200
    assert config.json()["temporarySessions"] is True
    assert "MEMORY_SERVICE_URI" in web_app._PUBLIC_SERVER_ENV_KEYS


async def test_artifact_service_uri_configures_adk(app_factory) -> None:
    app = app_factory(ARTIFACT_SERVICE_URI="gs://test-dossier-artifacts/")
    async with _client(app) as client:
        config = await client.get("/runtime-config.json")

    assert config.status_code == 200
    assert "ARTIFACT_SERVICE_URI" in web_app._PUBLIC_SERVER_ENV_KEYS


@pytest.mark.parametrize(
    "uri",
    [
        "gs://",
        "gs://test-bucket/subpath",
        "gs://test-bucket?project=example",
        "gs://user@test-bucket",
    ],
)
def test_rejects_invalid_gcs_artifact_service_uri(monkeypatch, uri: str) -> None:
    monkeypatch.setenv("ARTIFACT_SERVICE_URI", uri)
    with pytest.raises(RuntimeError, match="ARTIFACT_SERVICE_URI"):
        web_app.create_app()


async def test_default_llm_model_configures_adk(app_factory) -> None:
    app = app_factory(DEFAULT_LLM_MODEL="gemini-2.5-flash")
    async with _client(app) as client:
        config = await client.get("/runtime-config.json")

    assert config.status_code == 200
    assert "DEFAULT_LLM_MODEL" in web_app._PUBLIC_SERVER_ENV_KEYS
