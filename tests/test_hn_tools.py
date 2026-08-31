import pytest

from hn_signal_scout.tools.hacker_news import scan_hn, search_hn


@pytest.mark.asyncio
async def test_scan_tool_returns_bounded_error_for_invalid_feed() -> None:
    result = await scan_hn(["frontpage"], max_stories=1000)
    assert result["ok"] is False
    assert "invalid HN feeds" in result["error"]


@pytest.mark.asyncio
async def test_search_tool_returns_bounded_error_for_empty_query() -> None:
    result = await search_hn("   ")
    assert result["ok"] is False
    assert result["source"] == "algolia_hn_search_api"
    assert "must not be empty" in result["error"]
