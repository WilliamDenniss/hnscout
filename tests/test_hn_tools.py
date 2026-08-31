import pytest

from hn_signal_scout.tools.hacker_news import scan_hn


@pytest.mark.asyncio
async def test_scan_tool_returns_bounded_error_for_invalid_feed() -> None:
    result = await scan_hn(["frontpage"], max_stories=1000)
    assert result["ok"] is False
    assert "invalid HN feeds" in result["error"]
