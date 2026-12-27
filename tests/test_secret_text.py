import pytest

from nightshift.secret_text import HIDDEN, hide
from nightshift.services.agents import new_token


@pytest.mark.parametrize(
    "secret",
    [
        "sk-proj-" + "a1B2_c3D4-" * 4,
        "sk_live_" + "a1B2" * 6,
        "ghp_" + "a1B2" * 9,
        "github_pat_" + "a1B2" * 8,
        "xoxb-1234567890-abcdef",
        "AKIA" + "ABCD1234" * 2,
        "AIza" + "a1B2c" * 7,
        ".".join(["eyJ" + "a1B2" * 5, "eyJ" + "c3D4" * 5, "e5F6" * 6]),
        "-----BEGIN RSA PRIVATE KEY-----\nabc\ndef\n-----END RSA PRIVATE KEY-----",
        "-----BEGIN PRIVATE KEY-----\nabc",
    ],
)
def test_keys_are_hidden(secret):
    assert hide(f"Use {secret}") == f"Use {HIDDEN}"


def test_our_own_tokens_are_hidden():
    assert hide(f"My key is {new_token()}.") == f"My key is {HIDDEN}."


def test_a_password_in_an_address_is_hidden():
    assert hide("postgres://me:hunter2@db.example/x") == f"postgres://{HIDDEN}@db.example/x"


@pytest.mark.parametrize(
    "text",
    [
        "The task-based plan costs $120. Ask about risk-free-cancellation-until-friday.",
        "https://www.booking.com/hotel/us/inn.html?aid=304142&label=gen173nr-1FCAEoggI46AdIM1gEaGqIAQ",
        "task_id: 0b5e2c1e-6e1c-4b0e-9d7e-1f2a3b4c5d6e at 10:30, call https://a.example:8443/x",
        "https://maps.example/@36.6002,-121.8947,14z",
    ],
)
def test_ordinary_text_is_untouched(text):
    assert hide(text) == text
