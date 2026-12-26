from xml.etree import ElementTree

from nightshift.web.connecting import KINDS, OTHER
from nightshift.web.templating import HERE

STATIC = HERE / "static"


def test_every_known_product_has_a_logo_and_a_colour():
    logos = {symbol.get("id") for symbol in ElementTree.parse(STATIC / "agents.svg").getroot()}
    styles = (STATIC / "nightshift.css").read_text()
    for kind in KINDS:
        if kind is not OTHER:
            assert kind.brand in logos
            assert f".by-{kind.brand}" in styles
