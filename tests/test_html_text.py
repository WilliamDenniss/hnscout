from hn_signal_scout.util.html_text import html_to_plain_text


def test_html_is_decoded_and_stripped() -> None:
    result = html_to_plain_text("Hello &amp; <i>goodbye</i><p>next<br>line")
    assert result == "Hello & goodbye\n\nnext\nline"


def test_plain_text_is_bounded() -> None:
    assert html_to_plain_text("abcdefgh", limit=5) == "abcd…"
