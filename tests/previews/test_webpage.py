import json
import time

import pytest

from nightshift import webpage

ADDRESS = "https://stay.example/hotels/sea"


def read(html: str) -> webpage.Page:
    page = webpage.read(html.encode(), ADDRESS)
    assert page
    return page


def selling(*offers: object, **more: object) -> str:
    things = [{"@type": "Product", "name": "Sea room", "offers": offer, **more} for offer in offers]
    return f'<title>Sea</title><script type="application/ld+json">{json.dumps(things)}</script>'


def test_open_graph_comes_first():
    page = read(
        """<html><head><title>Fallback</title>
        <meta content="Sea &amp; Sand's &quot;best&quot; > all" property="og:title">
        <meta property='og:title' content='Second'>
        <META NAME="twitter:description" CONTENT="By the
        beach">
        <meta property="og:site_name" content="Stay"><meta property="og:image" content="/sea view.jpg">"""
    )
    assert page.title == 'Sea & Sand\'s "best" > all'
    assert page.description == "By the beach"
    assert page.site == "Stay"
    assert page.picture == "https://stay.example/sea%20view.jpg"
    assert page.price == ""


def test_a_plain_title_is_enough():
    assert read("<title>\n Sea &amp; Sand \u202e</title>").title == "Sea & Sand"


@pytest.mark.parametrize(
    ("offer", "price"),
    [
        ({"price": "149.00", "priceCurrency": "USD"}, "$149"),
        ({"price": 1299.5, "priceCurrency": "eur"}, "€1,299.50"),
        ({"lowPrice": "52", "highPrice": "90", "priceCurrency": "USD"}, "From $52"),
        ([{"price": 9, "priceCurrency": "GBP"}, {"price": 7, "priceCurrency": "GBP"}], "From £7"),
        ({"price": "8000", "priceCurrency": "JPY"}, "JPY 8,000"),
        ([{"price": 9, "priceCurrency": "GBP"}, {"price": 7, "priceCurrency": "USD"}], ""),
        ({"price": "0", "priceCurrency": "USD"}, ""),
        ({"price": "12,50", "priceCurrency": "EUR"}, ""),
        ({"price": "9"}, ""),
        ({"price": True, "priceCurrency": "USD"}, ""),
        ({"price": "1e999", "priceCurrency": "USD"}, ""),
        ({"price": {"a": 1}, "priceCurrency": ["USD"]}, ""),
    ],
)
def test_a_price_is_shown_only_when_it_is_clear(offer, price):
    assert read(selling(offer)).price == price


def test_a_list_of_things_has_no_single_price():
    offer = {"price": "9", "priceCurrency": "USD"}
    assert read(selling(offer, offer)).price == ""


def test_price_tags_in_the_head_count():
    tags = '<meta property="product:price:amount" content="1,250"><meta property="og:title" content="x">'
    assert read(tags).price == ""
    good = '<meta property="product:price:{}" content="{}">'
    assert read("<title>x</title>" + good.format("amount", "35.50") + good.format("currency", "USD")).price == "$35.50"


@pytest.mark.parametrize(
    "html",
    [
        "",
        "<p>No title</p>",
        "<title>Just a moment...</title>",
        "<title>Access Denied</title>",
        "<title>Robot Check</title>",
        "<title>403 Forbidden</title>",
        "<title>Page not found</title>",
        "<title>Log in | Stay</title>",
        "<title>\u200b\u202e</title>",
    ],
)
def test_error_pages_and_robot_checks_are_not_shown_as_the_page(html):
    assert webpage.read(html.encode(), ADDRESS) is None


def test_long_words_from_a_site_are_cut():
    page = read(f'<meta property="og:title" content="{"a" * 3000}"><meta name="description" content="{"b " * 1500}">')
    assert len(page.title) == 160
    assert len(page.description) <= 240


@pytest.mark.parametrize(
    "body",
    [
        "<meta " * 170_000,
        '<meta content="' * 70_000,
        "<title>" * 140_000,
        '<script type="application/ld+json">' * 28_000,
        '<script type="application/ld+json">' + "[" * 1_000_000,
        '<script type="application/ld+json">' + "[" * 500_000 + "]" * 500_000 + "</script>",
        '<script type="application/ld+json">[' + "{}," * 300_000 + "{}]</script>",
        '<script type="application/ld+json">' + "9" * 1_000_000 + "</script>",
        "<!--" * 250_000,
        "<title>" + "&" * 1_000_000,
        ("<meta " + "a" * 7900 + ">") * 130,
        ("<meta " + "a=& " * 1900 + ">") * 130,
    ],
    ids=range(12),
)
def test_hostile_pages_are_read_quickly(body):
    started = time.process_time()
    webpage.read(body.encode(), ADDRESS)
    assert time.process_time() - started < 3


def test_other_encodings_do_not_break_the_page():
    assert webpage.read("<title>Caf\xe9 \xe9\xe9\xe9\xe9</title>".encode("latin-1"), ADDRESS) == read(
        "<title>Café éééé</title>"
    )


def test_a_picture_address_must_be_one_we_could_link_to():
    for address in ("javascript:alert(1)", "https://u@evil.example/x.png", "data:image/png;base64,AAAA", "//[bad"):
        assert read(f'<title>x</title><meta property="og:image" content="{address}">').picture == ""
