import sys

import pytest

from nightshift import cli

UNREACHABLE = "postgresql+psycopg://nightshift:hunter2@127.0.0.1:1/nightshift"


@pytest.fixture
def run(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)

    def run(**values: str) -> str:
        for name in ("OWNER_PASSWORD", "SECRET_KEY", "DATABASE_URL", "PUBLIC_URL"):
            monkeypatch.delenv(f"NIGHTSHIFT_{name}", raising=False)
        for name, value in values.items():
            monkeypatch.setenv(f"NIGHTSHIFT_{name}", value)
        monkeypatch.setattr(sys, "argv", ["nightshift", "migrate"])
        with pytest.raises(SystemExit) as stopped:
            cli.main()
        return str(stopped.value)

    return run


def test_names_every_bad_setting_without_showing_its_value(run):
    message = run(OWNER_PASSWORD="tooshort")
    assert "NIGHTSHIFT_OWNER_PASSWORD" in message
    assert "NIGHTSHIFT_SECRET_KEY" in message
    assert "tooshort" not in message


def test_unreachable_database_is_reported_without_the_password(run):
    message = run(OWNER_PASSWORD="p" * 12, SECRET_KEY="s" * 32, DATABASE_URL=UNREACHABLE)
    assert "NIGHTSHIFT_DATABASE_URL" in message
    assert "hunter2" not in message


def test_malformed_database_url_is_reported(run):
    message = run(OWNER_PASSWORD="p" * 12, SECRET_KEY="s" * 32, DATABASE_URL="hunter2")
    assert "not a valid database URL" in message
    assert "hunter2" not in message
