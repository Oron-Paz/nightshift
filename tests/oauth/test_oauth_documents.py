import asyncio
import functools
import json

import httpx2
import pytest

from nightshift.errors import Invalid
from nightshift.oauth import documents
from nightshift.oauth.clients import parse_document

URL = "https://app.example/oauth/client.json"
DOCUMENT = {
    "client_id": URL,
    "client_name": "Example App",
    "redirect_uris": ["https://app.example/callback"],
    "token_endpoint_auth_method": "none",
}


@pytest.fixture
def web(monkeypatch):
    requests = []

    def serve(response=None, addresses=("93.184.215.14",)):
        async def resolve(host, port, **options):
            return [(None, None, None, "", (address, port)) for address in addresses]

        def handle(request):
            requests.append(request)
            return response or httpx2.Response(200, stream=httpx2.ByteStream(json.dumps(DOCUMENT).encode()))

        client = functools.partial(httpx2.AsyncClient, transport=httpx2.MockTransport(handle))
        monkeypatch.setattr(documents.anyio, "getaddrinfo", resolve)
        monkeypatch.setattr(documents.httpx2, "AsyncClient", client)
        return requests

    return serve


def fetch(url=URL):
    return asyncio.run(documents.fetch_client(url))


def test_fetch_connects_to_the_address_it_checked(web):
    requests = web()
    assert fetch()["redirect_uris"] == ["https://app.example/callback"]
    (request,) = requests
    assert request.url.host == "93.184.215.14"
    assert request.headers["host"] == "app.example"
    assert request.extensions["sni_hostname"] == "app.example"


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "10.0.0.5", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1"],
)
def test_private_addresses_are_never_contacted(web, address):
    requests = web(addresses=("93.184.215.14", address))
    with pytest.raises(Invalid):
        fetch()
    assert requests == []


@pytest.mark.parametrize(
    "url",
    [
        "http://app.example/client.json",
        "https://app.example",
        "https://app.example/",
        "https://app.example:8443/client.json",
        "https://user@app.example/client.json",
        "https://app.example/a/../client.json",
        "https://app.example/client.json#x",
        "https://app.example\\@10.0.0.1/client.json",
    ],
)
def test_unsafe_document_urls_are_refused(web, url):
    requests = web()
    with pytest.raises(Invalid):
        fetch(url)
    assert requests == []


@pytest.mark.parametrize(
    "response",
    [
        httpx2.Response(302, headers={"location": "https://10.0.0.1/"}),
        httpx2.Response(404),
        httpx2.Response(200, stream=httpx2.ByteStream(b" " * (documents.MAX_DOCUMENT_BYTES + 1))),
        httpx2.Response(200, stream=httpx2.ByteStream(b"not json")),
    ],
)
def test_unusable_responses_are_refused(web, response):
    requests = web(response)
    with pytest.raises(Invalid):
        fetch()
    assert len(requests) == 1


def test_slow_documents_time_out(web, monkeypatch):
    web()

    async def hang(*args, **options):
        await asyncio.sleep(10)

    monkeypatch.setattr(documents, "TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(documents.anyio, "getaddrinfo", hang)
    with pytest.raises(Invalid):
        fetch()


def test_document_must_name_its_own_url():
    with pytest.raises(Invalid):
        parse_document(json.dumps(DOCUMENT).encode(), "https://other.example/client.json")


@pytest.mark.parametrize(
    ("methods", "accepted"),
    [
        ({"token_endpoint_auth_method": "none"}, True),
        ({"token_endpoint_auth_method": "private_key_jwt"}, False),
        (
            {
                "token_endpoint_auth_method": "private_key_jwt",
                "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"],
            },
            True,
        ),
    ],
)
def test_document_must_allow_public_clients(methods, accepted):
    body = json.dumps(DOCUMENT | methods).encode()
    if accepted:
        assert parse_document(body, URL)["token_endpoint_auth_method"] == "none"
    else:
        with pytest.raises(Invalid):
            parse_document(body, URL)
