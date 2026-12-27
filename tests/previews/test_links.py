import pytest

from nightshift import limits, links
from nightshift.links import Link


def found(text: str) -> list[Link]:
    return [piece for piece in links.pieces(text) if isinstance(piece, Link)]


@pytest.mark.parametrize(
    ("text", "url"),
    [
        ("See https://a.example/x.", "https://a.example/x"),
        ("(https://a.example/x)", "https://a.example/x"),
        ("https://a.example/Big_Sur_(city)", "https://a.example/Big_Sur_(city)"),
        ("[Monterey hostel](https://a.example/x)", "https://a.example/x"),
        ("**https://a.example/x**", "https://a.example/x"),
        ("HTTPS://A.example/X", "https://a.example/X"),
        ("http://a.example:8080/x?y=1&z=2#w", "http://a.example:8080/x?y=1&z=2#w"),
        ("https://a.example/café menu", "https://a.example/caf%C3%A9"),
        ("“https://a.example/x”", "https://a.example/x"),
        ("https://a.example/100%25", "https://a.example/100%25"),
    ],
)
def test_addresses_in_a_sentence_become_links(text, url):
    (link,) = found(text)
    assert link.url == url
    assert "".join(piece if isinstance(piece, str) else piece.text for piece in links.pieces(text)) == text


@pytest.mark.parametrize(
    "text",
    [
        "https://booking.com@evil.example/pay",
        "https://booking.com:443@evil.example/pay",
        "https://user:secret@evil.example/",
        "https://booking.com%40evil.example/",
        "https://booking.com%2f@evil.example/",
        "https://booking.com／evil.example/",
        "https://booking.com℀evil.example/",
        "https://a..example/",
        "https://-/",
        "https://localhost/admin",
        "https://a.example:99999999/",
        "https://[::1]/",
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "ftp://a.example/x",
        "xhttps://a.example/",
        "https://" + "a" * 300 + ".example/",
        "https://a.example/" + "x" * 2000,
    ],
)
def test_misleading_or_unusable_addresses_stay_plain_text(text):
    assert links.pieces(text) == [text]


@pytest.mark.parametrize(
    ("text", "host"),
    [
        ("https://bооking.com/hotel", "xn--bking-jyea.com"),
        ("https://münchen.example/bier", "xn--mnchen-3ya.example"),
        ("https://booking.com∕evil.example/", "xn--comevil-ef0d.example"),
        ("https://ｅｖｉｌ.example/x", "evil.example"),
        ("https://booking。example/x", "booking.example"),
    ],
)
def test_lookalike_sites_show_their_real_address(text, host):
    (link,) = found(text)
    assert link.host.endswith(host)
    assert link.text == link.url
    assert link.text.isascii()


@pytest.mark.parametrize("hidden", ["\u202e", "\u2066", "\u200b", "\u00ad", "\u2060", "\ufe0f", "\u3164", "\U000e0061"])
def test_a_link_ends_where_hidden_characters_start(hidden):
    (link,) = found(f"https://booking.example{hidden}@evil.example/x")
    assert link.url == link.text == "https://booking.example"


def test_a_backslash_cannot_move_a_link_to_another_site():
    (link,) = found("https://booking.example\\@evil.example/x")
    assert link.url == "https://booking.example"


def test_each_page_gets_one_card_and_there_are_only_a_few():
    text = "https://a.example/1 http://a.example/1 https://a.example/1#photos " + " ".join(
        f"https://a.example/{number}" for number in range(2, 20)
    )
    assert [link.page for link in links.pages(text)] == [f"https://a.example/{number}" for number in range(1, 5)]
    assert limits.LINKS_PER_TEXT == 4


@pytest.mark.parametrize(
    ("url", "path"),
    [
        ("https://a.example/hotel/us/monterey-hostel.html?aid=1", "hotel / us / monterey hostel"),
        ("https://a.example/caf%C3%A9_au+lait/", "café au lait"),
        ("https://a.example/%E2%80%AEgnp.exe", "gnp.exe"),
        ("https://a.example/", ""),
    ],
)
def test_paths_are_readable(url, path):
    (link,) = found(url)
    assert link.path == path
